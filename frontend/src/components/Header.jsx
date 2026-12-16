import { Truck } from "lucide-react";

export function Header({ healthStatus }) {
  const badge = (() => {
    if (healthStatus === "ok") {
      return {
        dot: "bg-emerald-500",
        text: "Backend Connected",
        cls: "bg-emerald-50 text-emerald-800 border-emerald-200",
      };
    }
    if (healthStatus === "error") {
      return {
        dot: "bg-red-500",
        text: "Backend Unreachable",
        cls: "bg-red-50 text-red-800 border-red-200",
      };
    }
    return {
      dot: "bg-slate-400",
      text: "Checking Backend...",
      cls: "bg-slate-100 text-slate-700 border-slate-200",
    };
  })();

  return (
    <header className="border-b border-slate-200 bg-[#0f2744] text-white">
      <div className="mx-auto flex max-w-[1600px] flex-wrap items-center justify-between gap-2 px-4 py-2.5 sm:px-6">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-md bg-white/10 text-white">
            <Truck className="h-4 w-4" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight sm:text-base">
              Weather-Aware Truck Routing
            </h1>
            <p className="text-xs text-slate-300">
              Fleet Route Weather Risk &amp; Dispatch Decision Support
            </p>
          </div>
        </div>

        <div
          className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${badge.cls}`}
          role="status"
          aria-live="polite"
        >
          <span className={`h-2 w-2 rounded-full ${badge.dot}`} aria-hidden="true" />
          <span>{badge.text}</span>
        </div>
      </div>
    </header>
  );
}
