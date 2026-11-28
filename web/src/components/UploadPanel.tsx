"use client";

import { useRef, useState } from "react";
import { Crosshair, Eraser, Eye, EyeOff, Loader2, MapPin, Route, Search, Upload } from "lucide-react";
import type { RegionAnalytics, RegionInfo } from "@/lib/types";

interface UploadPanelProps {
  regions: RegionInfo[];
  analytics: RegionAnalytics | null;
  selectedRegionSlug: string;
  onSelectRegion: (slug: string) => void;
  drawMode: boolean;
  onToggleDrawMode: () => void;
  polygonPointCount: number;
  onClearPolygon: () => void;
  showCoverage: boolean;
  onToggleCoverage: () => void;
  showRoads: boolean;
  onToggleRoads: () => void;
  isSearching: boolean;
  jobStatusText: string | null;
  onSubmitSearch: (file: File) => void;
}

export default function UploadPanel({
  regions,
  analytics,
  selectedRegionSlug,
  onSelectRegion,
  drawMode,
  onToggleDrawMode,
  polygonPointCount,
  onClearPolygon,
  showCoverage,
  onToggleCoverage,
  showRoads,
  onToggleRoads,
  isSearching,
  jobStatusText,
  onSubmitSearch,
}: UploadPanelProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  const activeRegion = regions.find((r) => r.slug === selectedRegionSlug) || null;

  const handleFile = (file: File | null) => {
    if (!file) return;
    setSelectedFile(file);
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    setPreviewUrl(URL.createObjectURL(file));
  };

  return (
    <aside className="flex flex-col gap-4 rounded-xl border border-slate-800 bg-panel p-4">
      <div>
        <div className="flex items-center justify-between">
          <h1 className="text-lg font-semibold tracking-tight text-white">GeoLocate AI</h1>
          <span className="rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-300 ring-1 ring-sky-500/30">
            Find Street · Teresina
          </span>
        </div>
        <p className="mt-1 text-xs text-slate-400">
          Geolocalização visual em nível de rua e edifício dentro de uma região delimitada.
        </p>
      </div>

      {/* Seleção de Região */}
      <div className="space-y-2">
        <label htmlFor="region-select" className="block text-xs font-medium text-slate-300">
          1. Região geográfica de busca
        </label>
        <select
          id="region-select"
          value={selectedRegionSlug}
          onChange={(e) => onSelectRegion(e.target.value)}
          className="w-full rounded-lg border border-slate-700 bg-surface px-3 py-2 text-sm text-slate-100 focus:border-sky-400 focus:outline-none"
        >
          {regions.map((r) => (
            <option key={r.slug} value={r.slug}>
              {r.name}
            </option>
          ))}
        </select>

        {activeRegion && (
          <div className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-[11px]">
            <div className="grid grid-cols-3 gap-2 text-center">
              <div>
                <div className="font-semibold text-sky-300">
                  {activeRegion.faiss_count.toLocaleString("pt-BR")}
                </div>
                <div className="text-slate-400">Vetores FAISS</div>
              </div>
              <div>
                <div className="font-semibold text-slate-200">
                  {(analytics?.total_named_streets ?? activeRegion.osm_roads_count).toLocaleString("pt-BR")}
                </div>
                <div className="text-slate-400">
                  {analytics
                    ? `Ruas (${analytics.street_coverage_pct}% cobertas)`
                    : "Vias OSM"}
                </div>
              </div>
              <div>
                <div className="font-semibold text-emerald-300">
                  {(analytics?.gazetteer_total ?? activeRegion.gazetteer_count ?? 0).toLocaleString("pt-BR")}
                </div>
                <div className="text-slate-400">End./POIs IBGE</div>
              </div>
            </div>
            {activeRegion.source_counts && Object.keys(activeRegion.source_counts).length > 0 && (
              <div className="flex flex-wrap gap-1 border-t border-slate-800/80 pt-1.5 text-[10px] text-slate-300">
                {Object.entries(activeRegion.source_counts).map(([src, cnt]) => (
                  <span key={src} className="rounded bg-slate-900 px-1.5 py-0.5 ring-1 ring-slate-800">
                    {src}: <strong>{cnt}</strong>
                  </span>
                ))}
                {analytics && analytics.ocr_indexed_count > 0 && (
                  <span className="rounded bg-slate-900 px-1.5 py-0.5 ring-1 ring-slate-800">
                    OCR: <strong>{analytics.ocr_indexed_count}</strong>
                  </span>
                )}
              </div>
            )}
          </div>
        )}

        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={onToggleDrawMode}
            className={`inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
              drawMode
                ? "border-amber-400 bg-amber-500/20 text-amber-200"
                : "border-slate-700 bg-surface text-slate-200 hover:border-slate-500"
            }`}
          >
            <Crosshair className="h-3.5 w-3.5" />
            {drawMode ? "Concluir polígono" : "Recortar área"}
          </button>

          {polygonPointCount > 0 && (
            <button
              type="button"
              onClick={onClearPolygon}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-surface px-2.5 py-1.5 text-xs text-slate-300 hover:border-rose-500/60 hover:text-rose-300"
              title="Limpar polígono customizado"
            >
              <Eraser className="h-3.5 w-3.5" />
              Limpar ({polygonPointCount})
            </button>
          )}

          <button
            type="button"
            onClick={onToggleCoverage}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs transition ${
              showCoverage
                ? "border-sky-500/60 bg-sky-500/15 text-sky-200"
                : "border-slate-700 bg-surface text-slate-300"
            }`}
            title="Mostrar/ocultar pontos indexados"
          >
            {showCoverage ? <Eye className="h-3.5 w-3.5 text-sky-400" /> : <EyeOff className="h-3.5 w-3.5" />}
            Fotos
          </button>

          <button
            type="button"
            onClick={onToggleRoads}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs transition ${
              showRoads
                ? "border-emerald-500/60 bg-emerald-500/15 text-emerald-200"
                : "border-slate-700 bg-surface text-slate-300"
            }`}
            title="Mostrar vias cobertas vs sem cobertura"
          >
            <Route className="h-3.5 w-3.5" />
            Vias
          </button>
        </div>
      </div>

      {/* Upload da foto investigada */}
      <div className="space-y-2">
        <span className="block text-xs font-medium text-slate-300">
          2. Fotografia investigada (EXIF/GPS removidos automaticamente)
        </span>
        <div
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            e.preventDefault();
            handleFile(e.dataTransfer.files?.[0] || null);
          }}
          onClick={() => inputRef.current?.click()}
          className="group cursor-pointer rounded-xl border border-dashed border-slate-700 bg-slate-950/60 p-3 text-center transition hover:border-sky-400"
        >
          <input
            ref={inputRef}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={(e) => handleFile(e.target.files?.[0] || null)}
          />
          {previewUrl ? (
            <div className="space-y-2">
              <img
                src={previewUrl}
                alt="Pré-visualização da fotografia investigada"
                className="mx-auto max-h-48 w-full rounded-lg object-cover"
              />
              <p className="truncate text-[11px] text-slate-400">{selectedFile?.name}</p>
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2 py-5 text-slate-400">
              <Upload className="h-6 w-6 text-sky-400 group-hover:scale-110 transition-transform" />
              <span className="text-xs">Arraste uma foto ou clique para selecionar</span>
              <span className="text-[11px] text-slate-500">
                Analisa arquitetura, vegetação, via e textos (se existirem)
              </span>
            </div>
          )}
        </div>
      </div>

      <button
        type="button"
        disabled={!selectedFile || isSearching || (activeRegion?.faiss_count ?? 0) === 0}
        onClick={() => selectedFile && onSubmitSearch(selectedFile)}
        className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:bg-slate-700 disabled:text-slate-400"
      >
        {isSearching ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" />
            Analisando cena...
          </>
        ) : (
          <>
            <Search className="h-4 w-4" />
            Localizar 10 candidatos
          </>
        )}
      </button>

      {activeRegion && activeRegion.faiss_count === 0 && (
        <p className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
          <MapPin className="mr-1 inline h-3.5 w-3.5" />
          Nenhum vetor indexado nesta região ainda. Execute{" "}
          <code className="font-mono">npm run bootstrap:teresina</code> para indexar Teresina.
        </p>
      )}

      {jobStatusText && (
        <div className="rounded-lg border border-sky-500/30 bg-sky-500/10 px-3 py-2 text-xs text-sky-200">
          {jobStatusText}
        </div>
      )}
    </aside>
  );
}
