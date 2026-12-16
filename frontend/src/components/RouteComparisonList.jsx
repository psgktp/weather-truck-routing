import { RouteCard } from "./RouteCard";

export function RouteComparisonList({
  planResult,
  selectedRouteId,
  activeTimezone,
  onSelectRoute,
}) {
  if (!planResult || !Array.isArray(planResult.routes) || planResult.routes.length === 0) {
    return null;
  }

  const rankingsById = new Map(
    (planResult.rankings || []).map((rk) => [rk.route_id, rk])
  );

  return (
    <section aria-label="Route comparison cards" className="space-y-2.5">
      <div className="flex items-center justify-between">
        <h2 className="text-sm font-semibold text-[#0f2744]">
          Route Comparison ({planResult.routes.length}{" "}
          {planResult.routes.length === 1 ? "route" : "routes"})
        </h2>
        <span className="text-[11px] text-slate-500">
          Click a route to inspect on map
        </span>
      </div>

      <div className="space-y-2.5">
        {planResult.routes.map((route) => (
          <RouteCard
            key={route.route_id}
            route={route}
            isSelected={route.route_id === selectedRouteId}
            isRecommended={route.route_id === planResult.recommended_route_id}
            rankInfo={rankingsById.get(route.route_id)}
            activeTimezone={activeTimezone}
            onSelect={onSelectRoute}
          />
        ))}
      </div>
    </section>
  );
}
