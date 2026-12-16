import { CheckCircle2, Info, ShieldAlert } from "lucide-react";

export function RecommendationPanel({ planResult }) {
  if (!planResult) return null;

  const {
    recommended_route_id: recommendedId,
    recommendation_explanation: explanation,
    decision_criteria: criteria = [],
  } = planResult;

  const isEligible = Boolean(recommendedId);

  return (
    <section
      aria-label="Route recommendation"
      className={`rounded-lg border p-3.5 shadow-xs ${
        isEligible
          ? "border-emerald-300 bg-emerald-50/70"
          : "border-purple-300 bg-purple-50"
      }`}
    >
      <div className="flex items-start gap-2.5">
        {isEligible ? (
          <CheckCircle2
            className="mt-0.5 h-5 w-5 shrink-0 text-emerald-700"
            aria-hidden="true"
          />
        ) : (
          <ShieldAlert
            className="mt-0.5 h-5 w-5 shrink-0 text-purple-900"
            aria-hidden="true"
          />
        )}
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2
              className={`text-sm font-semibold ${
                isEligible ? "text-emerald-950" : "text-purple-950"
              }`}
            >
              {isEligible
                ? `Recommended Route: ${recommendedId}`
                : "No Route Eligible for Recommendation"}
            </h2>
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                isEligible
                  ? "bg-emerald-700 text-white"
                  : "bg-purple-900 text-white"
              }`}
            >
              {isEligible ? "Recommended" : "Action Required"}
            </span>
          </div>

          <p className="text-xs leading-relaxed text-slate-800">{explanation}</p>

          {criteria.length > 0 ? (
            <div className="rounded border border-slate-200/80 bg-white/80 px-2.5 py-2">
              <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                Ranking Priority Order
              </p>
              <ol className="grid grid-cols-1 gap-0.5 text-xs text-slate-700 sm:grid-cols-2">
                {criteria.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ol>
            </div>
          ) : null}

          <p className="flex items-start gap-1.5 text-[11px] text-slate-600">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-slate-500" aria-hidden="true" />
            <span>
              Notice: Recommendations are forecast-based decision support under
              assessment rules and are not a guarantee of real-world road safety.
            </span>
          </p>
        </div>
      </div>
    </section>
  );
}
