import { useEffect, useMemo, useRef, useState } from "react";
import {
  LngLatBounds,
  Map as MapLibreMap,
  Marker,
  NavigationControl,
  ScaleControl,
  setWorkerUrl,
} from "maplibre-gl";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { Maximize2 } from "lucide-react";
import { RISK_CONFIG, RISK_LEVELS, getRiskColor } from "../constants/risk";
import { getWeatherCellStyle } from "../constants/weather";

setWorkerUrl(maplibreWorkerUrl);

export const OPENFREEMAP_STYLE_URL =
  "https://tiles.openfreemap.org/styles/liberty";
const DEFAULT_CENTER = [-96.0, 38.5];
const DEFAULT_ZOOM = 3.7;

const SOURCE_SEGMENTS = "route-segments-src";
const SOURCE_CHECKPOINTS = "route-checkpoints-src";
const SOURCE_HEATMAP_ANCHOR = "weather-heatmap-anchor-src";

const LAYER_HEATMAP_FILL = "weather-heatmap-fill";
const LAYER_HEATMAP_OUTLINE = "weather-heatmap-outline";
const LAYER_HEATMAP_ANCHOR = "weather-heatmap-anchor-layer";
const LAYER_SEG_UNSELECTED = "route-segments-unselected";
const LAYER_SEG_SELECTED_CASING = "route-segments-selected-casing";
const LAYER_SEG_SELECTED = "route-segments-selected";
const LAYER_CP_UNSELECTED = "route-checkpoints-unselected";
const LAYER_CP_SELECTED = "route-checkpoints-selected";

function buildSegmentsGeoJson(planResult, selectedRouteId) {
  const features = [];
  for (const route of planResult?.routes || []) {
    const isSelected = route.route_id === selectedRouteId;
    for (const seg of route.segments || []) {
      features.push({
        type: "Feature",
        properties: {
          route_id: route.route_id,
          segment_index: seg.segment_index,
          risk_level: seg.risk_level,
          color: getRiskColor(seg.risk_level),
          is_selected: isSelected,
        },
        geometry: seg.geometry,
      });
    }
  }
  return { type: "FeatureCollection", features };
}

function buildCheckpointsGeoJson(planResult, selectedRouteId, selectedCheckpoint) {
  const features = [];
  for (const route of planResult?.routes || []) {
    const isSelectedRoute = route.route_id === selectedRouteId;
    for (const cp of route.checkpoints || []) {
      const riskLevel = cp.risk?.risk_level || "Unknown";
      const isSelectedCp =
        selectedCheckpoint?.checkpoint_id === cp.checkpoint_id &&
        selectedCheckpoint?.routeId === route.route_id;
      features.push({
        type: "Feature",
        properties: {
          checkpoint_id: cp.checkpoint_id,
          route_id: route.route_id,
          risk_level: riskLevel,
          color: getRiskColor(riskLevel),
          is_selected_route: isSelectedRoute,
          is_selected_checkpoint: isSelectedCp,
        },
        geometry: {
          type: "Point",
          coordinates: [cp.longitude, cp.latitude],
        },
      });
    }
  }
  return { type: "FeatureCollection", features };
}

function computeRoutesBounds(planResult) {
  const bounds = new LngLatBounds();
  let count = 0;
  for (const route of planResult?.routes || []) {
    for (const coord of route.geometry?.coordinates || []) {
      bounds.extend(coord);
      count += 1;
    }
  }
  return count > 0 ? bounds : null;
}

function createEndpointElement(kind, title) {
  const el = document.createElement("div");
  el.setAttribute("role", "img");
  el.setAttribute("aria-label", title);
  el.title = title;
  el.className =
    "flex h-7 w-7 items-center justify-center rounded-full border-2 border-white text-xs font-bold text-white shadow-md";
  el.style.backgroundColor = kind === "origin" ? "#0f2744" : "#b91c1c";
  el.textContent = kind === "origin" ? "O" : "D";
  return el;
}

function buildHeatmapGeoJson(forecastData, weatherMode, hourOffset) {
  const cells = forecastData?.cells;
  if (!Array.isArray(cells) || cells.length === 0) {
    return { type: "FeatureCollection", features: [] };
  }
  const halfLat = (forecastData.sampling?.cell_lat_deg || 0.25) / 2.0;
  const halfLon = (forecastData.sampling?.cell_lon_deg || 0.3) / 2.0;

  const features = cells.map((cell) => {
    const val = cell[weatherMode]?.[hourOffset] ?? null;
    const style = getWeatherCellStyle(weatherMode, val);
    const minLon = cell.longitude - halfLon;
    const maxLon = cell.longitude + halfLon;
    const minLat = cell.latitude - halfLat;
    const maxLat = cell.latitude + halfLat;

    return {
      type: "Feature",
      properties: {
        cell_id: cell.cell_id,
        color: style.color,
        opacity: style.opacity,
      },
      geometry: {
        type: "Polygon",
        coordinates: [
          [
            [minLon, minLat],
            [maxLon, minLat],
            [maxLon, maxLat],
            [minLon, maxLat],
            [minLon, minLat],
          ],
        ],
      },
    };
  });

  return { type: "FeatureCollection", features };
}

export function RouteMap({
  planResult,
  selectedRouteId,
  selectedCheckpoint,
  forecastData,
  heatmapEnabled = true,
  weatherMode = "wind",
  hourOffset = 0,
  onSelectRoute,
  onSelectCheckpoint,
}) {
  const containerRef = useRef(null);
  const mapRef = useRef(null);
  const isMapReadyRef = useRef(false);
  const markersRef = useRef({ origin: null, destination: null });
  const lastFittedPlanRef = useRef(null);
  const heatmapRafRef = useRef(null);

  const callbacksRef = useRef({ onSelectRoute, onSelectCheckpoint });
  callbacksRef.current = { onSelectRoute, onSelectCheckpoint };

  const stateRef = useRef({
    planResult,
    selectedRouteId,
    selectedCheckpoint,
    forecastData,
    heatmapEnabled,
    weatherMode,
    hourOffset,
  });
  stateRef.current = {
    planResult,
    selectedRouteId,
    selectedCheckpoint,
    forecastData,
    heatmapEnabled,
    weatherMode,
    hourOffset,
  };

  const [mapError, setMapError] = useState(null);

  const checkpointLookup = useMemo(() => {
    const map = new Map();
    for (const route of planResult?.routes || []) {
      for (const cp of route.checkpoints || []) {
        map.set(`${route.route_id}::${cp.checkpoint_id}`, cp);
      }
    }
    return map;
  }, [planResult]);
  const checkpointLookupRef = useRef(checkpointLookup);
  checkpointLookupRef.current = checkpointLookup;

  const syncMapData = () => {
    const map = mapRef.current;
    if (!map || !isMapReadyRef.current) return;

    const { planResult: plan, selectedRouteId: selRoute, selectedCheckpoint: selCp } =
      stateRef.current;

    const segSource = map.getSource(SOURCE_SEGMENTS);
    if (segSource) {
      segSource.setData(buildSegmentsGeoJson(plan, selRoute));
    }

    const cpSource = map.getSource(SOURCE_CHECKPOINTS);
    if (cpSource) {
      cpSource.setData(buildCheckpointsGeoJson(plan, selRoute, selCp));
    }

    // Update 2 endpoint markers (Origin and Destination)
    markersRef.current.origin?.remove();
    markersRef.current.destination?.remove();
    markersRef.current = { origin: null, destination: null };

    const origin = plan?.request?.origin;
    const dest = plan?.request?.destination;
    if (origin && typeof origin.longitude === "number") {
      markersRef.current.origin = new Marker({
        element: createEndpointElement("origin", `Origin: ${origin.name}`),
      })
        .setLngLat([origin.longitude, origin.latitude])
        .addTo(map);
    }
    if (dest && typeof dest.longitude === "number") {
      markersRef.current.destination = new Marker({
        element: createEndpointElement("destination", `Destination: ${dest.name}`),
      })
        .setLngLat([dest.longitude, dest.latitude])
        .addTo(map);
    }

    if (plan && lastFittedPlanRef.current !== plan) {
      const bounds = computeRoutesBounds(plan);
      if (bounds) {
        map.fitBounds(bounds, {
          padding: { top: 55, bottom: 75, left: 55, right: 55 },
          maxZoom: 11,
          duration: 600,
        });
      }
      lastFittedPlanRef.current = plan;
    }
  };

  const syncHeatmapData = () => {
    const map = mapRef.current;
    if (!map || !isMapReadyRef.current) return;

    const {
      forecastData: fc,
      heatmapEnabled: enabled,
      weatherMode: mode,
      hourOffset: hour,
    } = stateRef.current;

    const heatmapSrc = map.getSource(SOURCE_HEATMAP_ANCHOR);
    if (heatmapSrc) {
      heatmapSrc.setData(
        enabled && fc ? buildHeatmapGeoJson(fc, mode, hour) : { type: "FeatureCollection", features: [] }
      );
    }

    const vis = enabled && fc ? "visible" : "none";
    if (map.getLayer(LAYER_HEATMAP_FILL)) {
      map.setLayoutProperty(LAYER_HEATMAP_FILL, "visibility", vis);
    }
    if (map.getLayer(LAYER_HEATMAP_OUTLINE)) {
      map.setLayoutProperty(LAYER_HEATMAP_OUTLINE, "visibility", vis);
    }
  };

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    let map;
    try {
      map = new MapLibreMap({
        container: containerRef.current,
        style: OPENFREEMAP_STYLE_URL,
        center: DEFAULT_CENTER,
        zoom: DEFAULT_ZOOM,
        attributionControl: true,
      });
    } catch {
      setMapError("Interactive map could not be initialized in this browser.");
      return undefined;
    }

    mapRef.current = map;
    map.addControl(new NavigationControl({ visualizePitch: false }), "top-right");
    map.addControl(new ScaleControl({ unit: "imperial" }), "top-left");

    const handleLoad = () => {
      // Dedicated weather heatmap layers beneath route polylines and checkpoints
      map.addSource(SOURCE_HEATMAP_ANCHOR, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: LAYER_HEATMAP_ANCHOR,
        type: "circle",
        source: SOURCE_HEATMAP_ANCHOR,
        layout: { visibility: "none" },
        paint: { "circle-radius": 0 },
      });
      map.addLayer({
        id: LAYER_HEATMAP_FILL,
        type: "fill",
        source: SOURCE_HEATMAP_ANCHOR,
        layout: { visibility: "none" },
        paint: {
          "fill-color": ["get", "color"],
          "fill-opacity": ["get", "opacity"],
        },
      });
      map.addLayer({
        id: LAYER_HEATMAP_OUTLINE,
        type: "line",
        source: SOURCE_HEATMAP_ANCHOR,
        layout: { visibility: "none" },
        paint: {
          "line-color": "#475569",
          "line-width": 0.5,
          "line-opacity": 0.16,
        },
      });

      map.addSource(SOURCE_SEGMENTS, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addSource(SOURCE_CHECKPOINTS, {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });

      map.addLayer({
        id: LAYER_SEG_UNSELECTED,
        type: "line",
        source: SOURCE_SEGMENTS,
        filter: ["!", ["get", "is_selected"]],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": 4,
          "line-opacity": 0.45,
        },
      });

      map.addLayer({
        id: LAYER_SEG_SELECTED_CASING,
        type: "line",
        source: SOURCE_SEGMENTS,
        filter: ["get", "is_selected"],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": "#0f2744",
          "line-width": 10,
          "line-opacity": 0.9,
        },
      });

      map.addLayer({
        id: LAYER_SEG_SELECTED,
        type: "line",
        source: SOURCE_SEGMENTS,
        filter: ["get", "is_selected"],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": 6,
          "line-opacity": 1.0,
        },
      });

      map.addLayer({
        id: LAYER_CP_UNSELECTED,
        type: "circle",
        source: SOURCE_CHECKPOINTS,
        filter: ["!", ["get", "is_selected_route"]],
        paint: {
          "circle-radius": 4,
          "circle-color": ["get", "color"],
          "circle-opacity": 0.5,
          "circle-stroke-width": 1,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.addLayer({
        id: LAYER_CP_SELECTED,
        type: "circle",
        source: SOURCE_CHECKPOINTS,
        filter: ["get", "is_selected_route"],
        paint: {
          "circle-radius": [
            "case",
            ["get", "is_selected_checkpoint"],
            9,
            6,
          ],
          "circle-color": ["get", "color"],
          "circle-opacity": 1,
          "circle-stroke-width": [
            "case",
            ["get", "is_selected_checkpoint"],
            3,
            2,
          ],
          "circle-stroke-color": [
            "case",
            ["get", "is_selected_checkpoint"],
            "#0f2744",
            "#ffffff",
          ],
        },
      });

      isMapReadyRef.current = true;
      syncMapData();
      syncHeatmapData();
    };

    const interactiveLayers = [
      LAYER_CP_SELECTED,
      LAYER_CP_UNSELECTED,
      LAYER_SEG_SELECTED,
      LAYER_SEG_UNSELECTED,
    ];

    const handleClick = (e) => {
      if (!isMapReadyRef.current) return;
      const features = map.queryRenderedFeatures(e.point, {
        layers: interactiveLayers,
      });
      if (!features || features.length === 0) return;

      // Prioritize checkpoints first; prefer selected route checkpoint if overlapping
      const cpHits = features.filter(
        (f) =>
          f.layer.id === LAYER_CP_SELECTED || f.layer.id === LAYER_CP_UNSELECTED
      );
      if (cpHits.length > 0) {
        const preferred =
          cpHits.find(
            (f) => f.properties.route_id === stateRef.current.selectedRouteId
          ) || cpHits[0];
        const key = `${preferred.properties.route_id}::${preferred.properties.checkpoint_id}`;
        const cpObj = checkpointLookupRef.current.get(key);
        if (cpObj) {
          callbacksRef.current.onSelectCheckpoint(
            cpObj,
            preferred.properties.route_id
          );
          return;
        }
      }

      // Route click: if overlapping routes hit, prefer an unselected route to make switching easy
      const segHits = features.filter(
        (f) =>
          f.layer.id === LAYER_SEG_SELECTED || f.layer.id === LAYER_SEG_UNSELECTED
      );
      if (segHits.length > 0) {
        const distinctRoutes = [...new Set(segHits.map((f) => f.properties.route_id))];
        const nonSelected = distinctRoutes.find(
          (id) => id !== stateRef.current.selectedRouteId
        );
        const targetRouteId = nonSelected || distinctRoutes[0];
        callbacksRef.current.onSelectRoute(targetRouteId);
      }
    };

    const handleMouseMove = (e) => {
      if (!isMapReadyRef.current) return;
      const features = map.queryRenderedFeatures(e.point, {
        layers: interactiveLayers,
      });
      map.getCanvas().style.cursor = features.length > 0 ? "pointer" : "";
    };

    const handleError = (ev) => {
      if (ev?.error?.message && ev.error.message.toLowerCase().includes("webgl")) {
        setMapError("WebGL is unavailable for interactive map rendering.");
      }
    };

    map.on("load", handleLoad);
    map.on("click", handleClick);
    map.on("mousemove", handleMouseMove);
    map.on("error", handleError);

    return () => {
      if (heatmapRafRef.current) {
        cancelAnimationFrame(heatmapRafRef.current);
      }
      isMapReadyRef.current = false;
      markersRef.current.origin?.remove();
      markersRef.current.destination?.remove();
      map.off("load", handleLoad);
      map.off("click", handleClick);
      map.off("mousemove", handleMouseMove);
      map.off("error", handleError);
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    syncMapData();
  }, [planResult, selectedRouteId, selectedCheckpoint]);

  useEffect(() => {
    if (heatmapRafRef.current) {
      cancelAnimationFrame(heatmapRafRef.current);
    }
    heatmapRafRef.current = requestAnimationFrame(() => {
      heatmapRafRef.current = null;
      syncHeatmapData();
    });
  }, [forecastData, heatmapEnabled, weatherMode, hourOffset]);

  const handleFitRoutes = () => {
    const map = mapRef.current;
    if (!map || !planResult) return;
    const bounds = computeRoutesBounds(planResult);
    if (bounds) {
      map.fitBounds(bounds, {
        padding: { top: 55, bottom: 75, left: 55, right: 55 },
        maxZoom: 11,
        duration: 500,
      });
    }
  };

  return (
    <div className="space-y-2 sm:relative sm:space-y-0">
      <div className="relative h-[400px] w-full overflow-hidden rounded-lg border border-slate-200 bg-slate-100 shadow-xs sm:h-[520px] lg:h-[620px]">
        <div
          ref={containerRef}
          className="h-full w-full"
          aria-label="Interactive truck route weather risk map"
        />

        {mapError ? (
          <div className="absolute inset-0 flex items-center justify-center bg-slate-100 p-4 text-center text-sm text-slate-700">
            {mapError}
          </div>
        ) : null}

        {!planResult && !mapError ? (
          <div className="pointer-events-none absolute top-11 left-3 max-w-xs rounded-md border border-slate-200 bg-white/95 px-3 py-2 shadow-sm">
            <p className="text-xs font-semibold text-[#0f2744]">
              Ready to Analyze Routes
            </p>
            <p className="mt-0.5 text-[11px] text-slate-600">
              Select an origin, destination, departure time, and cargo weight to
              visualize truck routes and weather risk checkpoints.
            </p>
          </div>
        ) : null}

        {planResult && !mapError ? (
          <button
            type="button"
            onClick={handleFitRoutes}
            className="absolute top-2.5 right-12 inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white/95 px-2.5 py-1.5 text-xs font-medium text-slate-800 shadow-sm hover:bg-slate-50"
          >
            <Maximize2 className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Fit Routes</span>
          </button>
        ) : null}
      </div>

      {/* Risk Legend: below map on mobile so controls/attribution never overlap; floating on sm+ */}
      <div
        aria-label="Route weather risk legend"
        className="rounded-md border border-slate-200 bg-white/95 px-2.5 py-2 shadow-xs backdrop-blur-xs sm:absolute sm:bottom-3 sm:left-3 sm:z-10 sm:shadow-sm"
      >
        <p className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-600">
          Weather Risk Legend
        </p>
        <div className="grid grid-cols-3 gap-x-3 gap-y-1">
          {RISK_LEVELS.map((level) => (
            <div key={level} className="flex items-center gap-1.5 text-[11px] text-slate-800">
              <span
                className={`h-2.5 w-2.5 shrink-0 rounded-full ${RISK_CONFIG[level].dotClass}`}
                aria-hidden="true"
              />
              <span>{level}</span>
            </div>
          ))}
        </div>
        <div className="mt-1.5 flex items-center gap-3 border-t border-slate-100 pt-1 text-[10px] text-slate-600">
          <span className="inline-flex items-center gap-1">
            <span className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-full bg-[#0f2744] text-[8px] font-bold text-white">
              O
            </span>
            Origin
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-flex h-3.5 w-3.5 items-center justify-center rounded-full bg-[#b91c1c] text-[8px] font-bold text-white">
              D
            </span>
            Destination
          </span>
        </div>
      </div>
    </div>
  );
}
