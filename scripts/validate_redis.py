"""Standalone Upstash Redis REST validation script.

Verifies:
- Upstash Redis REST HTTPS connection (PING)
- Write and read permissions (SET / GET)
- Temporary key expiration (SET EX + PTTL + expiry verification)
- Atomic counter operations (INCR / INCRBY)
- Compatibility with routing_api.services.quota.RESERVE_LUA (EVAL)
- Cleanup of all temporary validation keys

Uses Python standard library (with certifi if installed for TLS CA bundle)
and never exposes Redis credentials, URLs, tokens, or TomTom API keys.
"""

from __future__ import annotations

import ast
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REQUEST_TIMEOUT_SECONDS = 5
PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = PROJECT_ROOT / ".env"
QUOTA_SERVICE_PATH = PROJECT_ROOT / "backend" / "routing_api" / "services" / "quota.py"
TEST_KEY_PREFIX = "weather-truck-routing:validate"

FALLBACK_RESERVE_LUA = """
local cost = tonumber(ARGV[1])
local wait = 0
local counts = {}
for i, key in ipairs(KEYS) do
    local limit = tonumber(ARGV[2 * i])
    local current = redis.call('GET', key)
    counts[i] = current or false
    if cost > limit then
        return -1
    end
    if (tonumber(current) or 0) + cost > limit then
        local ttl = redis.call('PTTL', key)
        if ttl < 0 then
            return redis.error_reply('quota counter has no expiry')
        end
        wait = math.max(wait, math.ceil(ttl / 1000), 1)
    end
end
if wait > 0 then
    return wait
end
for i, key in ipairs(KEYS) do
    if counts[i] then
        redis.call('INCRBY', key, cost)
    else
        redis.call('SET', key, cost, 'EX', tonumber(ARGV[2 * i + 1]))
    end
end
return 0
"""


@dataclass
class CheckResult:
    name: str
    status: str  # PASS | FAIL | SKIPPED
    latency_ms: str
    details: str


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Mirror quota.py allow_redirects=False so credentials are never forwarded."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url, code, f"Unexpected HTTP redirect ({code})", headers, fp
        )


def load_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


def get_credentials() -> tuple[str, str, list[str]]:
    """Return (redis_url, redis_token, all_secrets_to_redact)."""
    env_values = load_env_file(ENV_PATH)
    url = (
        os.environ.get("UPSTASH_REDIS_REST_URL", "").strip()
        or env_values.get("UPSTASH_REDIS_REST_URL", "").strip()
    ).rstrip("/")
    token = (
        os.environ.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
        or env_values.get("UPSTASH_REDIS_REST_TOKEN", "").strip()
    )
    tomtom_key = (
        os.environ.get("TOMTOM_API_KEY", "").strip()
        or env_values.get("TOMTOM_API_KEY", "").strip()
    )

    secrets: list[str] = []
    for item in (url, token, tomtom_key):
        if item:
            secrets.append(item)
    if url:
        parsed = urllib.parse.urlsplit(url)
        if parsed.hostname:
            secrets.append(parsed.hostname)
    return url, token, secrets


def sanitize_text(text: str, secrets: list[str]) -> str:
    cleaned = str(text)
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "***REDACTED***")
    return cleaned


def load_quota_lua() -> tuple[str, str]:
    """Load RESERVE_LUA directly from quota.py without importing Django."""
    if QUOTA_SERVICE_PATH.is_file():
        try:
            tree = ast.parse(QUOTA_SERVICE_PATH.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "RESERVE_LUA":
                            val = ast.literal_eval(node.value)
                            if isinstance(val, str) and val.strip():
                                return val, "quota.py"
        except Exception:
            pass
    return FALLBACK_RESERVE_LUA, "embedded fallback"


def build_ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # type: ignore

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def validate_rest_url(url: str) -> str | None:
    """Validate Upstash REST URL matches backend config/settings.py constraints."""
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return "UPSTASH_REDIS_REST_URL must be an HTTPS base URL without path, query, fragment, or userinfo."
    return None


def redis_command(
    url: str,
    token: str,
    command: list[Any],
    secrets: list[str],
    ssl_ctx: ssl.SSLContext,
) -> tuple[float, Any]:
    """Execute one Redis command via Upstash REST POST API."""
    body = json.dumps(command).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "SpotterAI-WeatherTruckRouting-RedisValidator/1.0",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl_ctx),
        _NoRedirectHandler(),
    )

    start = time.perf_counter()
    try:
        with opener.open(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            raw = resp.read().decode("utf-8")
            if resp.status != 200:
                raise RuntimeError(f"Unexpected HTTP {resp.status}")
            payload = json.loads(raw)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(
            sanitize_text(f"HTTP {exc.code} {exc.reason}", secrets)
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(
            sanitize_text(f"Network error: {getattr(exc, 'reason', exc)}", secrets)
        ) from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON from Redis REST endpoint: {exc.msg}") from exc

    if not isinstance(payload, dict) or "error" in payload:
        err = payload.get("error") if isinstance(payload, dict) else "unexpected payload"
        raise RuntimeError(sanitize_text(f"Redis command error: {err}", secrets))

    return elapsed_ms, payload.get("result")


def print_report(results: list[CheckResult]) -> None:
    print("\n=== Upstash Redis REST Validation Report ===")
    headers = ("Check", "Status", "Latency", "Details")
    rows = [(r.name, r.status, r.latency_ms, r.details) for r in results]
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    fmt = " | ".join(f"{{:<{w}}}" for w in widths)
    sep = "-+-".join("-" * w for w in widths)
    print(fmt.format(*headers))
    print(sep)
    for row in rows:
        print(fmt.format(*row))

    counts = {
        "PASS": sum(1 for r in results if r.status == "PASS"),
        "FAIL": sum(1 for r in results if r.status == "FAIL"),
        "SKIPPED": sum(1 for r in results if r.status == "SKIPPED"),
    }
    print(
        f"\nSummary: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['SKIPPED']} SKIPPED"
    )


def main() -> int:
    url, token, secrets = get_credentials()
    check_names = [
        "1. Redis Connection (PING)",
        "2. Write & Read (SET/GET)",
        "3. Key Expiration (EX/PTTL)",
        "4. Atomic Counters (INCR/INCRBY)",
        "5. Quota Lua Compatibility (EVAL)",
        "6. Temporary Key Cleanup (DEL)",
    ]

    if not url or not token:
        results = [
            CheckResult(
                name=name,
                status="SKIPPED",
                latency_ms="-",
                details="UPSTASH_REDIS_REST_URL or UPSTASH_REDIS_REST_TOKEN missing in .env.",
            )
            for name in check_names
        ]
        print_report(results)
        return 0

    url_err = validate_rest_url(url)
    if url_err:
        print_report(
            [CheckResult(name=check_names[0], status="FAIL", latency_ms="-", details=url_err)]
        )
        return 1

    ssl_ctx = build_ssl_context()
    run_id = uuid.uuid4().hex[:12]
    rw_key = f"{TEST_KEY_PREFIX}:{run_id}:rw"
    ttl_key = f"{TEST_KEY_PREFIX}:{run_id}:ttl"
    counter_key = f"{TEST_KEY_PREFIX}:{run_id}:counter"
    quota_tag = f"validate-{run_id}"
    quota_keys = [
        f"{TEST_KEY_PREFIX}:quota:{{{quota_tag}}}:60",
        f"{TEST_KEY_PREFIX}:quota:{{{quota_tag}}}:3600",
        f"{TEST_KEY_PREFIX}:quota:{{{quota_tag}}}:86400",
    ]
    all_temp_keys = [rw_key, ttl_key, counter_key, *quota_keys]

    results: list[CheckResult] = []
    try:
        # 1. Connection check
        try:
            ms, res = redis_command(url, token, ["PING"], secrets, ssl_ctx)
            if res != "PONG":
                raise RuntimeError(f"Expected PONG, got {res!r}")
            results.append(
                CheckResult(check_names[0], "PASS", f"{ms:.1f} ms", "PING -> PONG (TLS verified).")
            )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[0], "FAIL", "-", sanitize_text(str(exc), secrets))
            )
            print_report(results)
            return 1

        # 2. Write & Read check
        try:
            expected_val = f"ok-{run_id}"
            ms1, set_res = redis_command(
                url, token, ["SET", rw_key, expected_val, "EX", 60], secrets, ssl_ctx
            )
            ms2, get_res = redis_command(url, token, ["GET", rw_key], secrets, ssl_ctx)
            if set_res != "OK" or get_res != expected_val:
                raise RuntimeError(f"SET={set_res!r}, GET={get_res!r}")
            results.append(
                CheckResult(
                    check_names[1],
                    "PASS",
                    f"{(ms1 + ms2):.1f} ms",
                    f"SET & GET succeeded on prefix '{TEST_KEY_PREFIX}:*'.",
                )
            )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[1], "FAIL", "-", sanitize_text(str(exc), secrets))
            )

        # 3. Expiration check (SET EX 2 + PTTL + actual expiry wait)
        try:
            ms1, set_res = redis_command(
                url, token, ["SET", ttl_key, "expiring", "EX", 2], secrets, ssl_ctx
            )
            ms2, pttl = redis_command(url, token, ["PTTL", ttl_key], secrets, ssl_ctx)
            if set_res != "OK" or not isinstance(pttl, int) or not (0 < pttl <= 2000):
                raise RuntimeError(f"Expected 0 < PTTL <= 2000, got {pttl!r}")
            time.sleep(2.3)
            ms3, after_exp = redis_command(url, token, ["GET", ttl_key], secrets, ssl_ctx)
            if after_exp is not None:
                raise RuntimeError(f"Key did not expire after 2s TTL (GET={after_exp!r})")
            results.append(
                CheckResult(
                    check_names[2],
                    "PASS",
                    f"{(ms1 + ms2 + ms3):.1f} ms",
                    f"Initial PTTL={pttl} ms; verified GET returned null after 2s expiry.",
                )
            )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[2], "FAIL", "-", sanitize_text(str(exc), secrets))
            )

        # 4. Atomic counters
        try:
            ms1, c1 = redis_command(url, token, ["INCR", counter_key], secrets, ssl_ctx)
            ms2, c2 = redis_command(url, token, ["INCRBY", counter_key, 3], secrets, ssl_ctx)
            ms3, exp_ok = redis_command(url, token, ["EXPIRE", counter_key, 60], secrets, ssl_ctx)
            if c1 != 1 or c2 != 4 or exp_ok != 1:
                raise RuntimeError(f"Unexpected counter results: INCR={c1!r}, INCRBY={c2!r}, EXPIRE={exp_ok!r}")
            results.append(
                CheckResult(
                    check_names[3],
                    "PASS",
                    f"{(ms1 + ms2 + ms3):.1f} ms",
                    "INCR -> 1, INCRBY 3 -> 4, EXPIRE 60 -> 1.",
                )
            )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[3], "FAIL", "-", sanitize_text(str(exc), secrets))
            )

        # 5. Compatibility with quota.py RESERVE_LUA
        try:
            lua_script, lua_source = load_quota_lua()
            # Budget: min=3 (60s), hr=10 (3600s), day=20 (86400s)
            eval_allow = ["EVAL", lua_script, 3, *quota_keys, 2, 3, 60, 10, 3600, 20, 86400]
            eval_deny = ["EVAL", lua_script, 3, *quota_keys, 2, 3, 60, 10, 3600, 20, 86400]

            ms1, r_allow = redis_command(url, token, eval_allow, secrets, ssl_ctx)
            ms2, r_pttl = redis_command(url, token, ["PTTL", quota_keys[0]], secrets, ssl_ctx)
            ms3, r_deny = redis_command(url, token, eval_deny, secrets, ssl_ctx)

            if r_allow != 0:
                raise RuntimeError(f"Expected initial quota reservation 0, got {r_allow!r}")
            if not isinstance(r_pttl, int) or r_pttl <= 0:
                raise RuntimeError(f"Expected positive PTTL on quota window key, got {r_pttl!r}")
            if not isinstance(r_deny, int) or r_deny <= 0:
                raise RuntimeError(f"Expected positive retry-after seconds when over budget, got {r_deny!r}")

            results.append(
                CheckResult(
                    check_names[4],
                    "PASS",
                    f"{(ms1 + ms2 + ms3):.1f} ms",
                    f"EVAL ({lua_source}) allowed cost=2 (res=0, PTTL={r_pttl}ms) & blocked excess (retry_after={r_deny}s).",
                )
            )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[4], "FAIL", "-", sanitize_text(str(exc), secrets))
            )
    finally:
        # 6. Always remove temporary keys
        try:
            ms1, deleted = redis_command(url, token, ["DEL", *all_temp_keys], secrets, ssl_ctx)
            ms2, remaining = redis_command(url, token, ["EXISTS", *all_temp_keys], secrets, ssl_ctx)
            if remaining != 0:
                results.append(
                    CheckResult(
                        check_names[5],
                        "FAIL",
                        f"{(ms1 + ms2):.1f} ms",
                        f"Expected 0 remaining test keys, found {remaining}.",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        check_names[5],
                        "PASS",
                        f"{(ms1 + ms2):.1f} ms",
                        f"Deleted {deleted} temporary key(s); 0 remaining under '{TEST_KEY_PREFIX}:*'.",
                    )
                )
        except RuntimeError as exc:
            results.append(
                CheckResult(check_names[5], "FAIL", "-", sanitize_text(str(exc), secrets))
            )

    print_report(results)
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
