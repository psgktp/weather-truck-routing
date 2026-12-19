"""Shared fixed-window budgets for upstream API attempts."""

import requests
from django.conf import settings

from routing_api.exceptions import QuotaExceededError, QuotaUnavailableError

WINDOW_SECONDS = (60, 3600, 86400)
PROVIDER_NAMES = {
    "tomtom-routing": "TomTom Routing",
    "tomtom-geocoding": "TomTom Geocoding",
    "open-meteo": "Open-Meteo",
    "visual-crossing": "Visual Crossing",
}

# Redis runs the check and writes without interleaving any other commands.
# Each window starts with the first reservation after expiration.
RESERVE_LUA = """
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


def reserve_upstream_quota(provider: str, cost: int = 1) -> None:
    """Reserve before one HTTP attempt. Never retry an ambiguous reservation."""
    url = settings.UPSTASH_REDIS_REST_URL
    token = settings.UPSTASH_REDIS_REST_TOKEN
    if not (url and token):
        if settings.DJANGO_PRODUCTION or url or token:
            raise QuotaUnavailableError()
        return
    if type(cost) is not int or cost < 1:
        raise ValueError("Quota cost must be a positive integer.")

    # Keep each provider's windows in the same Redis cluster slot.
    prefix = f"weather-truck-routing:quota:{{{provider}}}"
    keys = [f"{prefix}:{seconds}" for seconds in WINDOW_SECONDS]
    args = [cost]
    for limit, seconds in zip(settings.UPSTREAM_QUOTA_LIMITS[provider], WINDOW_SECONDS, strict=True):
        args.extend((limit, seconds))

    try:
        response = requests.post(
            url,
            json=["EVAL", RESERVE_LUA, len(keys), *keys, *args],
            headers={"Authorization": f"Bearer {token}"},
            timeout=3,
            allow_redirects=False,
        )
        payload = response.json() if response.status_code == 200 else None
        result = payload.get("result") if isinstance(payload, dict) and "error" not in payload else None
        if type(result) is not int or not -1 <= result <= max(WINDOW_SECONDS):
            raise QuotaUnavailableError()
    except (requests.RequestException, ValueError):
        raise QuotaUnavailableError() from None

    if result == -1:
        raise QuotaExceededError(PROVIDER_NAMES[provider], retry_after=None)
    if result > 0:
        raise QuotaExceededError(PROVIDER_NAMES[provider], retry_after=result)
