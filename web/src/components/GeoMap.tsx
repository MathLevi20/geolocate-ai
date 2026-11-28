"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { Search, X } from "lucide-react";
import { resolveMediaUrl, searchGazetteer } from "@/lib/api";
import type { GazetteerHit, GeoJSON, RegionInfo, SearchCandidateItem } from "@/lib/types";

interface GeoMapProps {
  region: RegionInfo | null;
  coverage: GeoJSON.FeatureCollection | null;
  roads: GeoJSON.FeatureCollection | null;
  candidates: SearchCandidateItem[];
  gazetteerHits: GazetteerHit[];
  focusGazetteer: GazetteerHit | null;
  onFocusGazetteer: (hit: GazetteerHit | null) => void;
  selectedCandidateId: number | null;
  onSelectCandidate: (candidate: SearchCandidateItem) => void;
  drawMode: boolean;
  customPoints: Array<[number, number]>;
  onAddPolygonPoint: (lngLat: [number, number]) => void;
  showCoverage: boolean;
  showRoads: boolean;
}

type BasemapMode = "ofm-dark" | "osm-raster" | "google-maps";

const OSM_RASTER_STYLE: maplibregl.StyleSpecification = {
  version: 8,
  sources: {
    osm: {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution: "© OpenStreetMap contributors",
    },
  },
  layers: [{ id: "osm-raster", type: "raster", source: "osm" }],
};

const OPENFREEMAP_DARK_STYLE = "https://tiles.openfreemap.org/styles/dark";

const GOOGLE_MAPS_STYLE_URL =
  "https://maps.googleapis.com/maps/api/staticmap?size=600x400&style=feature:all|element:labels|visibility:off";

function makeHeadingCone(lon: number, lat: number, headingDeg: number): GeoJSON.Polygon {
  const radiusDeg = 0.00055; // ~60m cone visual
  const spread = 26;
  const coords: number[][] = [[lon, lat]];
  for (let angle = headingDeg - spread; angle <= headingDeg + spread; angle += 6) {
    const rad = ((90 - angle) * Math.PI) / 180;
    const x = lon + radiusDeg * Math.cos(rad);
    const y = lat + radiusDeg * Math.sin(rad);
    coords.push([x, y]);
  }
  coords.push([lon, lat]);
  return { type: "Polygon", coordinates: [coords] };
}

export default function GeoMap({
  region,
  coverage,
  roads,
  candidates,
  gazetteerHits,
  focusGazetteer,
  onFocusGazetteer,
  selectedCandidateId,
  onSelectCandidate,
  drawMode,
  customPoints,
  onAddPolygonPoint,
  showCoverage,
  showRoads,
}: GeoMapProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const markersRef = useRef<maplibregl.Marker[]>([]);
  const focusMarkerRef = useRef<maplibregl.Marker | null>(null);
  const gazMarkersRef = useRef<maplibregl.Marker[]>([]);
  const drawModeRef = useRef(drawMode);
  const onAddPointRef = useRef(onAddPolygonPoint);

  const [basemap, setBasemap] = useState<BasemapMode>("ofm-dark");
  const [searchText, setSearchText] = useState<string>("");
  const [searchResults, setSearchResults] = useState<GazetteerHit[]>([]);
  const [searchingGaz, setSearchingGaz] = useState<boolean>(false);

  // Mantém refs atualizadas para re-hidratar camadas após troca de estilo
  const regionRef = useRef(region);
  const coverageRef = useRef(coverage);
  const roadsRef = useRef(roads);
  const showCoverageRef = useRef(showCoverage);
  const showRoadsRef = useRef(showRoads);
  const customPointsRef = useRef(customPoints);

  drawModeRef.current = drawMode;
  onAddPointRef.current = onAddPolygonPoint;
  regionRef.current = region;
  coverageRef.current = coverage;
  roadsRef.current = roads;
  showCoverageRef.current = showCoverage;
  showRoadsRef.current = showRoads;
  customPointsRef.current = customPoints;

  useEffect(() => {
    const trimmed = searchText.trim();
    if (!region || trimmed.length < 2) {
      setSearchResults([]);
      return;
    }
    let active = true;
    const handle = setTimeout(async () => {
      setSearchingGaz(true);
      try {
        const res = await searchGazetteer(region.slug, trimmed);
        if (active) setSearchResults(res);
      } finally {
        if (active) setSearchingGaz(false);
      }
    }, 260);
    return () => {
      active = false;
      clearTimeout(handle);
    };
  }, [searchText, region]);

  const ensureOverlayLayers = useCallback((map: maplibregl.Map) => {
    if (!map.getSource("region-boundary")) {
      map.addSource("region-boundary", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "region-fill",
        type: "fill",
        source: "region-boundary",
        paint: { "fill-color": "#38bdf8", "fill-opacity": 0.04 },
      });
      map.addLayer({
        id: "region-line",
        type: "line",
        source: "region-boundary",
        paint: { "line-color": "#38bdf8", "line-width": 2, "line-dasharray": [3, 2] },
      });
    }

    if (!map.getSource("roads-coverage")) {
      map.addSource("roads-coverage", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "roads-uncovered-line",
        type: "line",
        source: "roads-coverage",
        filter: ["==", ["get", "covered"], false],
        paint: { "line-color": "#64748b", "line-width": 1.2, "line-opacity": 0.45 },
      });
      map.addLayer({
        id: "roads-covered-line",
        type: "line",
        source: "roads-coverage",
        filter: ["==", ["get", "covered"], true],
        paint: { "line-color": "#10b981", "line-width": 2.4, "line-opacity": 0.8 },
      });
    }

    if (!map.getSource("coverage-points")) {
      map.addSource("coverage-points", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "coverage-dots",
        type: "circle",
        source: "coverage-points",
        paint: {
          "circle-radius": 4,
          "circle-color": [
            "match",
            ["get", "source"],
            "panoramax",
            "#22d3ee",
            "wikimedia",
            "#f59e0b",
            "wikidata",
            "#fb923c",
            "osm_media",
            "#a78bfa",
            "google_maps",
            "#9013fe",
            "#38bdf8",
          ],
          "circle-opacity": 0.8,
          "circle-stroke-width": 1,
          "circle-stroke-color": "#083344",
        },
      });
    }

    if (!map.getSource("custom-poly")) {
      map.addSource("custom-poly", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "custom-poly-fill",
        type: "fill",
        source: "custom-poly",
        paint: { "fill-color": "#f59e0b", "fill-opacity": 0.16 },
      });
      map.addLayer({
        id: "custom-poly-line",
        type: "line",
        source: "custom-poly",
        paint: { "line-color": "#f59e0b", "line-width": 2.5 },
      });
    }

    if (!map.getSource("heading-cone")) {
      map.addSource("heading-cone", {
        type: "geojson",
        data: { type: "FeatureCollection", features: [] },
      });
      map.addLayer({
        id: "heading-cone-fill",
        type: "fill",
        source: "heading-cone",
        paint: { "fill-color": "#38bdf8", "fill-opacity": 0.28 },
      });
    }

    // Re-aplica dados atuais
    const reg = regionRef.current;
    if (reg) {
      const regSrc = map.getSource("region-boundary") as maplibregl.GeoJSONSource | undefined;
      regSrc?.setData({
        type: "Feature",
        geometry: reg.boundary_geojson,
        properties: {},
      } as never);
    }

    const rdsSrc = map.getSource("roads-coverage") as maplibregl.GeoJSONSource | undefined;
    rdsSrc?.setData(
      (showRoadsRef.current && roadsRef.current
        ? roadsRef.current
        : { type: "FeatureCollection", features: [] }) as never
    );

    const covSrc = map.getSource("coverage-points") as maplibregl.GeoJSONSource | undefined;
    covSrc?.setData(
      (showCoverageRef.current && coverageRef.current
        ? coverageRef.current
        : { type: "FeatureCollection", features: [] }) as never
    );

    const pts = customPointsRef.current;
    const polySrc = map.getSource("custom-poly") as maplibregl.GeoJSONSource | undefined;
    if (polySrc) {
      if (pts.length >= 3) {
        polySrc.setData({
          type: "Feature",
          geometry: { type: "Polygon", coordinates: [[...pts, pts[0]]] },
          properties: {},
        } as never);
      } else if (pts.length >= 2) {
        polySrc.setData({
          type: "Feature",
          geometry: { type: "LineString", coordinates: pts },
          properties: {},
        } as never);
      }
    }
  }, []);

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = new maplibregl.Map({
      container: containerRef.current,
      style: OPENFREEMAP_DARK_STYLE,
      center: [-42.801, -5.089],
      zoom: 12.5,
    });

    map.addControl(new maplibregl.NavigationControl(), "top-right");

    map.on("style.load", () => {
      ensureOverlayLayers(map);
    });

    map.on("error", (ev) => {
      if (ev?.error && String(ev.error).includes("openfreemap")) {
        setBasemap("osm-raster");
        map.setStyle(OSM_RASTER_STYLE);
      }
    });

    map.on("click", (e) => {
      if (drawModeRef.current) {
        onAddPointRef.current([e.lngLat.lng, e.lngLat.lat]);
        return;
      }
      if (!map.getLayer("coverage-dots")) return;
      const feats = map.queryRenderedFeatures(e.point, { layers: ["coverage-dots"] });
      if (feats.length > 0) {
        const feat = feats[0];
        const props = feat.properties || {};
        const coords = (feat.geometry as { coordinates?: [number, number] }).coordinates;
        const imgId = props.id;
        if (coords && imgId) {
          const wrap = document.createElement("div");
          wrap.className = "w-56 space-y-1.5 text-xs text-slate-900";
          const img = document.createElement("img");
          img.src = resolveMediaUrl(`/api/media/reference/${imgId}`);
          img.alt = String(props.title || "Referência");
          img.className = "h-28 w-full rounded object-cover";
          const title = document.createElement("div");
          title.className = "font-semibold leading-tight";
          title.textContent = String(props.title || props.address_hint || `Referência #${imgId}`);
          const meta = document.createElement("div");
          meta.className = "text-[10px] text-slate-600";
          meta.textContent = `${coords[1].toFixed(5)}, ${coords[0].toFixed(5)} · ${String(props.source || "")}`;
          wrap.append(img, title, meta);
          if (props.ocr_text) {
            const ocrDiv = document.createElement("div");
            ocrDiv.className = "rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-700";
            ocrDiv.textContent = `OCR: ${String(props.ocr_text).slice(0, 90)}`;
            wrap.append(ocrDiv);
          }
          new maplibregl.Popup({ closeButton: true, maxWidth: "250px" })
            .setLngLat(coords)
            .setDOMContent(wrap)
            .addTo(map);
        }
      }
    });

    map.on("mouseenter", "coverage-dots", () => {
      if (!drawModeRef.current) map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", "coverage-dots", () => {
      if (!drawModeRef.current) map.getCanvas().style.cursor = "";
    });

    mapRef.current = map;
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, [ensureOverlayLayers]);

  const handleToggleBasemap = (nextMode: BasemapMode) => {
    setBasemap(nextMode);
    const map = mapRef.current;
    if (!map) return;
    map.setStyle(
      nextMode === "ofm-dark"
        ? OPENFREEMAP_DARK_STYLE
        : nextMode === "osm-raster"
          ? OSM_RASTER_STYLE
          : GOOGLE_MAPS_STYLE_URL
    );
  };

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    map.getCanvas().style.cursor = drawMode ? "crosshair" : "";
  }, [drawMode]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !region) return;

    const updateRegion = () => {
      ensureOverlayLayers(map);
      const src = map.getSource("region-boundary") as maplibregl.GeoJSONSource | undefined;
      if (src) {
        src.setData({
          type: "Feature",
          geometry: region.boundary_geojson,
          properties: {},
        } as never);
      }
      const [minLon, minLat, maxLon, maxLat] = region.bbox;
      map.fitBounds(
        [
          [minLon, minLat],
          [maxLon, maxLat],
        ],
        { padding: 32, duration: 500 }
      );
    };

    if (map.isStyleLoaded()) updateRegion();
    else map.once("style.load", updateRegion);
  }, [region, ensureOverlayLayers]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const apply = () => {
      const src = map.getSource("coverage-points") as maplibregl.GeoJSONSource | undefined;
      if (src) {
        src.setData(
          (showCoverage && coverage ? coverage : { type: "FeatureCollection", features: [] }) as never
        );
      }
    };
    if (map.isStyleLoaded()) apply();
    else map.once("style.load", apply);
  }, [coverage, showCoverage]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const apply = () => {
      const src = map.getSource("roads-coverage") as maplibregl.GeoJSONSource | undefined;
      if (src) {
        src.setData(
          (showRoads && roads ? roads : { type: "FeatureCollection", features: [] }) as never
        );
      }
    };
    if (map.isStyleLoaded()) apply();
    else map.once("style.load", apply);
  }, [roads, showRoads]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const apply = () => {
      const src = map.getSource("custom-poly") as maplibregl.GeoJSONSource | undefined;
      if (!src) return;
      if (customPoints.length >= 3) {
        src.setData({
          type: "Feature",
          geometry: { type: "Polygon", coordinates: [[...customPoints, customPoints[0]]] },
          properties: {},
        } as never);
      } else if (customPoints.length >= 2) {
        src.setData({
          type: "Feature",
          geometry: { type: "LineString", coordinates: customPoints },
          properties: {},
        } as never);
      } else {
        src.setData({ type: "FeatureCollection", features: [] } as never);
      }
    };
    if (map.isStyleLoaded()) apply();
  }, [customPoints]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    gazMarkersRef.current.forEach((m) => m.remove());
    gazMarkersRef.current = [];
    for (const gh of gazetteerHits) {
      const el = document.createElement("div");
      el.className = "h-3.5 w-3.5 rotate-45 border-2 border-white bg-emerald-400 shadow";
      el.title = `Pista IBGE/OSM: ${gh.display_label}`;
      const m = new maplibregl.Marker({ element: el }).setLngLat([gh.lon, gh.lat]).addTo(map);
      gazMarkersRef.current.push(m);
    }
  }, [gazetteerHits]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (focusMarkerRef.current) {
      focusMarkerRef.current.remove();
      focusMarkerRef.current = null;
    }
    if (focusGazetteer) {
      const el = document.createElement("div");
      el.className =
        "flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-emerald-500 text-[10px] font-bold text-slate-950 shadow-lg";
      el.textContent = "★";
      focusMarkerRef.current = new maplibregl.Marker({ element: el })
        .setLngLat([focusGazetteer.lon, focusGazetteer.lat])
        .setPopup(
          new maplibregl.Popup({ offset: 14 }).setText(
            `${focusGazetteer.display_label} (${focusGazetteer.source})`
          )
        )
        .addTo(map);
      map.flyTo({ center: [focusGazetteer.lon, focusGazetteer.lat], zoom: 16.5, duration: 600 });
    }
  }, [focusGazetteer]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    markersRef.current.forEach((m) => m.remove());
    markersRef.current = [];

    for (const cand of candidates) {
      const isSelected = cand.id === selectedCandidateId;
      const el = document.createElement("button");
      el.type = "button";
      el.textContent = String(cand.rank);
      el.title = `#${cand.rank} · ${cand.address}`;
      el.className = [
        "flex h-7 w-7 items-center justify-center rounded-full text-xs font-bold shadow-lg transition-transform",
        isSelected
          ? "scale-125 bg-sky-400 text-slate-950 ring-4 ring-sky-400/40"
          : cand.human_label === "confirmed"
            ? "bg-emerald-400 text-slate-950 ring-2 ring-emerald-200"
            : cand.human_label === "rejected"
              ? "bg-slate-600 text-slate-200 opacity-60"
              : "bg-slate-900 text-sky-300 ring-2 ring-sky-400 hover:scale-110",
      ].join(" ");
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        onSelectCandidate(cand);
      });

      const marker = new maplibregl.Marker({ element: el })
        .setLngLat([cand.lon, cand.lat])
        .addTo(map);
      markersRef.current.push(marker);
    }

    const selected = candidates.find((c) => c.id === selectedCandidateId);
    const coneSrc = map.getSource("heading-cone") as maplibregl.GeoJSONSource | undefined;
    if (selected) {
      map.flyTo({ center: [selected.lon, selected.lat], zoom: Math.max(map.getZoom(), 15.5), duration: 550 });
      if (coneSrc && selected.heading_deg !== null) {
        coneSrc.setData({
          type: "Feature",
          geometry: makeHeadingCone(selected.lon, selected.lat, selected.heading_deg),
          properties: {},
        } as never);
      } else if (coneSrc) {
        coneSrc.setData({ type: "FeatureCollection", features: [] } as never);
      }
    } else if (coneSrc) {
      coneSrc.setData({ type: "FeatureCollection", features: [] } as never);
    }
  }, [candidates, selectedCandidateId, onSelectCandidate]);

  return (
    <div className="relative h-full w-full overflow-hidden rounded-xl border border-slate-800 bg-slate-950">
      <div ref={containerRef} className="h-full w-full" />

      <div className="absolute left-3 top-3 z-10 flex flex-col gap-2 sm:flex-row sm:items-start">
        <div className="flex items-center gap-1 rounded-lg border border-slate-700/80 bg-slate-950/90 p-1 text-[11px] shadow">
          <button
            type="button"
            onClick={() => handleToggleBasemap("ofm-dark")}
            className={`rounded px-2 py-1 font-medium transition ${
              basemap === "ofm-dark" ? "bg-sky-500 text-slate-950" : "text-slate-300 hover:text-white"
            }`}
          >
            Mapa Escuro
          </button>
          <button
            type="button"
            onClick={() => handleToggleBasemap("osm-raster")}
            className={`rounded px-2 py-1 font-medium transition ${
              basemap === "osm-raster" ? "bg-sky-500 text-slate-950" : "text-slate-300 hover:text-white"
            }`}
          >
            OSM Padrão
          </button>
          <button
            type="button"
            onClick={() => handleToggleBasemap("google-maps")}
            className={`rounded px-2 py-1 font-medium transition ${
              basemap === "google-maps" ? "bg-sky-500 text-slate-950" : "text-slate-300 hover:text-white"
            }`}
          >
            Google Maps
          </button>
        </div>

        <div className="relative w-72">
          <div className="flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-950/90 px-2.5 py-1.5 text-xs shadow">
            <Search className="h-3.5 w-3.5 shrink-0 text-slate-400" />
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Buscar rua, CEP ou comércio (IBGE/OSM)..."
              className="w-full bg-transparent text-slate-100 placeholder:text-slate-500 focus:outline-none"
            />
            {searchText && (
              <button
                type="button"
                onClick={() => {
                  setSearchText("");
                  setSearchResults([]);
                  onFocusGazetteer(null);
                }}
                className="text-slate-400 hover:text-white"
                aria-label="Limpar busca"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {(searchResults.length > 0 || searchingGaz) && (
            <div className="mt-1 max-h-60 overflow-y-auto rounded-lg border border-slate-700 bg-slate-950/95 p-1 text-xs shadow-xl">
              {searchingGaz && (
                <div className="px-2 py-1.5 text-[11px] text-slate-400">Buscando no CNEFE/OSM...</div>
              )}
              {searchResults.map((hit) => (
                <button
                  key={`${hit.source}-${hit.id}-${hit.lat}`}
                  type="button"
                  onClick={() => {
                    onFocusGazetteer(hit);
                    setSearchResults([]);
                  }}
                  className="flex w-full items-start justify-between gap-2 rounded px-2 py-1.5 text-left hover:bg-slate-800"
                >
                  <span className="line-clamp-2 text-slate-200">{hit.display_label}</span>
                  <span className="shrink-0 rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-emerald-300">
                    {hit.source}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Legenda compacta das camadas */}
      <div className="pointer-events-none absolute bottom-3 left-3 flex flex-wrap gap-2 rounded-lg border border-slate-800/80 bg-slate-950/85 px-2.5 py-1 text-[10px] text-slate-300">
        <span className="inline-flex items-center gap-1">
          <span className="h-2 w-2 rounded-full bg-cyan-400" /> Panoramax
        </span>
        <span className="inline-flex items-center gap-1">
          <span className="h-2 w-2 rounded-full bg-amber-400" /> Wikimedia / Wikidata
        </span>
        {showRoads && (
          <span className="inline-flex items-center gap-1">
            <span className="h-0.5 w-3 bg-emerald-400" /> Via coberta
          </span>
        )}
        {basemap === "google-maps" && (
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-purple-500" /> Google Maps
          </span>
        )}
      </div>

      {drawMode && (
        <div className="pointer-events-none absolute left-3 top-16 rounded-lg border border-amber-500/40 bg-slate-950/90 px-3 py-1.5 text-xs text-amber-200 shadow">
          Clique no mapa para marcar os vértices da sub-região ({customPoints.length} pontos)
        </div>
      )}
    </div>
  );
}
