"use client";

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { fetchNeighbors, resolveMediaUrl } from "@/lib/api";
import type { NeighborPhoto, SearchCandidateItem } from "@/lib/types";

interface CompareModalProps {
  queryImageUrl: string;
  candidate: SearchCandidateItem | null;
  onClose: () => void;
}

export default function CompareModal({ queryImageUrl, candidate, onClose }: CompareModalProps) {
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const [neighbors, setNeighbors] = useState<NeighborPhoto[]>([]);
  const [activeRefUrl, setActiveRefUrl] = useState<string>("");
  const [activeAttribution, setActiveAttribution] = useState<string>("");

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (candidate) {
      setActiveRefUrl(resolveMediaUrl(candidate.image_url));
      setActiveAttribution(candidate.attribution);
      if (!dialog.open) dialog.showModal();
      fetchNeighbors(candidate.reference_image_id).then(setNeighbors).catch(() => setNeighbors([]));
    } else if (dialog.open) {
      dialog.close();
    }
  }, [candidate]);

  if (!candidate) return null;

  return (
    <dialog
      ref={dialogRef}
      onClose={onClose}
      className="m-auto w-[min(96vw,1080px)] rounded-2xl border border-slate-700 bg-panel p-0 text-slate-100 backdrop:bg-black/80"
    >
      <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3">
        <div>
          <h2 className="text-sm font-semibold text-white">
            Validação Visual — Candidato #{candidate.rank}: {candidate.address}
          </h2>
          <p className="text-xs text-slate-400">
            {candidate.lat.toFixed(6)}, {candidate.lon.toFixed(6)} · Fonte: {candidate.source} ·{" "}
            {activeAttribution}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-white"
          aria-label="Fechar comparação"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <div className="grid gap-4 p-5 md:grid-cols-2">
        <div className="space-y-2">
          <div className="text-xs font-medium text-sky-300">Fotografia Investigada</div>
          <img
            src={resolveMediaUrl(queryImageUrl)}
            alt="Fotografia investigada"
            className="h-80 w-full rounded-xl border border-slate-800 bg-black object-contain"
          />
        </div>
        <div className="space-y-2">
          <div className="text-xs font-medium text-emerald-300">Imagem de Referência Georreferenciada</div>
          <img
            src={activeRefUrl}
            alt="Imagem de referência"
            className="h-80 w-full rounded-xl border border-slate-800 bg-black object-contain"
          />
        </div>
      </div>

      {neighbors.length > 1 && (
        <div className="border-t border-slate-800 px-5 py-3">
          <div className="mb-2 text-xs font-medium text-slate-300">
            Imagens próximas na via / sequência (para confirmar entorno e esquinas):
          </div>
          <div className="flex gap-2 overflow-x-auto pb-1">
            {neighbors.map((n) => {
              const url = resolveMediaUrl(n.image_url);
              const active = activeRefUrl === url;
              return (
                <button
                  key={n.reference_image_id}
                  type="button"
                  onClick={() => {
                    setActiveRefUrl(url);
                    setActiveAttribution(n.attribution);
                  }}
                  className={`shrink-0 rounded-lg border p-1 text-left transition ${
                    active ? "border-sky-400 bg-sky-500/15" : "border-slate-700 bg-slate-900"
                  }`}
                >
                  <img src={url} alt="Vizinho" className="h-14 w-20 rounded object-cover" />
                  <div className="mt-1 text-[10px] text-slate-300">
                    {n.is_current ? "Candidato" : `${n.distance_m} m`}
                  </div>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </dialog>
  );
}
