"use client";

import { AlertTriangle, Building2, Check, Columns2, Copy, HelpCircle, MapPin, X } from "lucide-react";
import { useState } from "react";
import { resolveMediaUrl } from "@/lib/api";
import type { GazetteerHit, HumanLabel, SearchCandidateItem, SearchJobResult } from "@/lib/types";

interface CandidateListProps {
  job: SearchJobResult | null;
  selectedCandidateId: number | null;
  onSelectCandidate: (cand: SearchCandidateItem) => void;
  onOpenCompare: (cand: SearchCandidateItem) => void;
  onFeedback: (candidateId: number, label: HumanLabel) => void;
  onFocusGazetteer?: (hit: GazetteerHit) => void;
}

export default function CandidateList({
  job,
  selectedCandidateId,
  onSelectCandidate,
  onOpenCompare,
  onFeedback,
  onFocusGazetteer,
}: CandidateListProps) {
  const [copiedId, setCopiedId] = useState<number | null>(null);

  if (!job) {
    return (
      <div className="flex h-full flex-col items-center justify-center rounded-xl border border-slate-800 bg-panel p-6 text-center text-sm text-slate-400">
        <MapPin className="mb-2 h-8 w-8 text-slate-600" />
        Selecione uma área de Teresina e envie uma fotografia para listar os 10 locais candidatos.
      </div>
    );
  }

  const copyCoords = async (cand: SearchCandidateItem) => {
    await navigator.clipboard.writeText(`${cand.lat.toFixed(6)}, ${cand.lon.toFixed(6)}`);
    setCopiedId(cand.id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden rounded-xl border border-slate-800 bg-panel p-4">
      <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-2.5 text-[11px] leading-relaxed text-amber-100">
        <div className="flex items-start gap-2">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
          <span>{job.disclaimer}</span>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-400">
        <span>
          <strong className="text-slate-200">{job.candidates.length}</strong> candidatos exibidos
          {job.total_candidates_scanned > 0 && ` (de ${job.total_candidates_scanned} na região)`}
        </span>
        <span>
          Re-ranker: <strong className="text-sky-300">{job.reranker_used || "-"}</strong>
          {job.latency_ms ? ` · ${(job.latency_ms / 1000).toFixed(1)}s` : ""}
        </span>
      </div>

      {job.query_ocr_text && (
        <div className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-1.5 text-[11px] text-slate-300">
          <span className="text-slate-500">OCR auxiliar detectado:</span> {job.query_ocr_text}
        </div>
      )}

      {job.gazetteer_hits && job.gazetteer_hits.length > 0 && (
        <div className="space-y-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-2.5 text-[11px]">
          <div className="flex items-center gap-1.5 font-medium text-emerald-200">
            <Building2 className="h-3.5 w-3.5 text-emerald-400" />
            Pistas textuais (IBGE CNEFE / OSM) compatíveis com OCR:
          </div>
          <div className="flex max-h-24 flex-col gap-1 overflow-y-auto">
            {job.gazetteer_hits.map((gh) => (
              <button
                key={`${gh.source}-${gh.id}-${gh.lat}`}
                type="button"
                onClick={() => onFocusGazetteer?.(gh)}
                className="flex items-center justify-between gap-2 rounded bg-slate-950/70 px-2 py-1 text-left text-slate-200 hover:bg-slate-900"
              >
                <span className="truncate">{gh.display_label}</span>
                <span className="shrink-0 text-[10px] text-emerald-300">{gh.source}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="flex-1 space-y-2.5 overflow-y-auto pr-1">
        {job.candidates.map((cand) => {
          const isSelected = cand.id === selectedCandidateId;
          return (
            <div
              key={cand.id}
              onClick={() => onSelectCandidate(cand)}
              className={`cursor-pointer rounded-xl border p-3 transition ${
                isSelected
                  ? "border-sky-400 bg-sky-500/10"
                  : "border-slate-800 bg-surface/60 hover:border-slate-600"
              }`}
            >
              <div className="flex gap-3">
                <img
                  src={resolveMediaUrl(cand.image_url)}
                  alt={`Candidato #${cand.rank}`}
                  className="h-20 w-28 shrink-0 rounded-lg border border-slate-700 object-cover"
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-sky-400 text-[11px] font-bold text-slate-950">
                        {cand.rank}
                      </span>
                      <span className="truncate text-sm font-medium text-white">{cand.address}</span>
                    </div>
                    <span
                      className="shrink-0 rounded bg-slate-900 px-2 py-0.5 text-xs font-semibold text-sky-300"
                      title="Índice relativo de similaridade (não é probabilidade)"
                    >
                      {cand.final_score.toFixed(1)}
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                    <span>
                      {cand.lat.toFixed(5)}, {cand.lon.toFixed(5)}
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        copyCoords(cand);
                      }}
                      className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300"
                    >
                      <Copy className="h-3 w-3" />
                      {copiedId === cand.id ? "Copiado" : "Copiar"}
                    </button>
                    <span>· {cand.source}</span>
                    {cand.heading_deg !== null && <span>· {Math.round(cand.heading_deg)}°</span>}
                  </div>

                  {cand.rationale && (
                    <p className="line-clamp-2 text-[11px] text-slate-300">{cand.rationale}</p>
                  )}

                  {cand.shared_elements.length > 0 && (
                    <div className="flex flex-wrap gap-1 pt-0.5">
                      {cand.shared_elements.map((el, i) => (
                        <span
                          key={i}
                          className="rounded bg-slate-900/90 px-1.5 py-0.5 text-[10px] text-slate-300 ring-1 ring-slate-700"
                        >
                          {el}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-2">
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onFeedback(cand.id, "confirmed");
                    }}
                    className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium ${
                      cand.human_label === "confirmed"
                        ? "bg-emerald-500 text-slate-950"
                        : "bg-slate-900 text-slate-300 hover:bg-emerald-500/20 hover:text-emerald-300"
                    }`}
                  >
                    <Check className="h-3 w-3" /> Confirmado
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onFeedback(cand.id, "plausible");
                    }}
                    className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium ${
                      cand.human_label === "plausible"
                        ? "bg-amber-400 text-slate-950"
                        : "bg-slate-900 text-slate-300 hover:bg-amber-500/20 hover:text-amber-300"
                    }`}
                  >
                    <HelpCircle className="h-3 w-3" /> Plausível
                  </button>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onFeedback(cand.id, "rejected");
                    }}
                    className={`inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] font-medium ${
                      cand.human_label === "rejected"
                        ? "bg-rose-500 text-white"
                        : "bg-slate-900 text-slate-300 hover:bg-rose-500/20 hover:text-rose-300"
                    }`}
                  >
                    <X className="h-3 w-3" /> Descartado
                  </button>
                </div>

                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    onOpenCompare(cand);
                  }}
                  className="inline-flex items-center gap-1 rounded bg-sky-500/15 px-2.5 py-1 text-[11px] font-medium text-sky-300 ring-1 ring-sky-500/30 hover:bg-sky-500/25"
                >
                  <Columns2 className="h-3 w-3" /> Comparar lado a lado
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
