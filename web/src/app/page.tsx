"use client";

import { useCallback, useEffect, useState } from "react";
import CandidateList from "@/components/CandidateList";
import CompareModal from "@/components/CompareModal";
import GeoMap from "@/components/GeoMap";
import UploadPanel from "@/components/UploadPanel";
import {
  fetchCoverage,
  fetchRegionAnalytics,
  fetchRegionRoads,
  fetchRegions,
  fetchSearchJob,
  sendCandidateFeedback,
  submitSearch,
} from "@/lib/api";
import type {
  GazetteerHit,
  GeoJSON,
  HumanLabel,
  RegionAnalytics,
  RegionInfo,
  SearchCandidateItem,
  SearchJobResult,
} from "@/lib/types";

export default function HomePage() {
  const [regions, setRegions] = useState<RegionInfo[]>([]);
  const [analytics, setAnalytics] = useState<RegionAnalytics | null>(null);
  const [selectedSlug, setSelectedSlug] = useState<string>("teresina-centro-leste");
  const [coverage, setCoverage] = useState<GeoJSON.FeatureCollection | null>(null);
  const [roads, setRoads] = useState<GeoJSON.FeatureCollection | null>(null);
  const [showCoverage, setShowCoverage] = useState<boolean>(true);
  const [showRoads, setShowRoads] = useState<boolean>(true);
  const [drawMode, setDrawMode] = useState<boolean>(false);
  const [customPoints, setCustomPoints] = useState<Array<[number, number]>>([]);
  const [focusGazetteer, setFocusGazetteer] = useState<GazetteerHit | null>(null);

  const [isSearching, setIsSearching] = useState<boolean>(false);
  const [job, setJob] = useState<SearchJobResult | null>(null);
  const [selectedCandidateId, setSelectedCandidateId] = useState<number | null>(null);
  const [compareCandidate, setCompareCandidate] = useState<SearchCandidateItem | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    fetchRegions()
      .then((list) => {
        setRegions(list);
        if (list.length > 0 && !list.some((r) => r.slug === selectedSlug)) {
          setSelectedSlug(list[0].slug);
        }
      })
      .catch((err) => setErrorMsg(err.message));
  }, []);

  useEffect(() => {
    if (!selectedSlug) return;
    fetchCoverage(selectedSlug).then(setCoverage).catch(() => setCoverage(null));
    fetchRegionAnalytics(selectedSlug).then(setAnalytics).catch(() => setAnalytics(null));
    if (showRoads) {
      fetchRegionRoads(selectedSlug).then(setRoads).catch(() => setRoads(null));
    }
  }, [selectedSlug, showRoads]);

  const activeRegion = regions.find((r) => r.slug === selectedSlug) || null;

  const customPolygon: GeoJSON.Polygon | null =
    customPoints.length >= 3
      ? { type: "Polygon", coordinates: [[...customPoints, customPoints[0]]] }
      : null;

  const handleSearch = async (file: File) => {
    setErrorMsg(null);
    setIsSearching(true);
    setSelectedCandidateId(null);
    try {
      const { job_id } = await submitSearch(file, selectedSlug, customPolygon);
      let attempts = 0;
      while (attempts < 120) {
        const res = await fetchSearchJob(job_id);
        setJob(res);
        if (res.status === "done" || res.status === "failed") {
          if (res.candidates.length > 0) {
            setSelectedCandidateId(res.candidates[0].id);
          }
          if (res.status === "failed") {
            setErrorMsg(res.error_message || "Falha ao processar busca.");
          }
          break;
        }
        await new Promise((r) => setTimeout(r, 700));
        attempts += 1;
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Erro ao enviar busca.");
    } finally {
      setIsSearching(false);
    }
  };

  const handleFeedback = async (candidateId: number, label: HumanLabel) => {
    if (!job) return;
    await sendCandidateFeedback(job.job_id, candidateId, label);
    setJob({
      ...job,
      candidates: job.candidates.map((c) => (c.id === candidateId ? { ...c, human_label: label } : c)),
    });
  };

  const handleAddPolygonPoint = useCallback((lngLat: [number, number]) => {
    setCustomPoints((prev) => [...prev, lngLat]);
  }, []);

  const statusText =
    isSearching && job
      ? `${job.status.toUpperCase()}: ${job.stage_detail || "Processando..."}`
      : errorMsg;

  return (
    <main className="mx-auto flex h-screen max-w-[1680px] flex-col gap-3 p-3 lg:grid lg:grid-cols-[350px_1fr_430px]">
      <UploadPanel
        regions={regions}
        analytics={analytics}
        selectedRegionSlug={selectedSlug}
        onSelectRegion={(slug) => {
          setSelectedSlug(slug);
          setCustomPoints([]);
          setFocusGazetteer(null);
        }}
        drawMode={drawMode}
        onToggleDrawMode={() => setDrawMode((v) => !v)}
        polygonPointCount={customPoints.length}
        onClearPolygon={() => setCustomPoints([])}
        showCoverage={showCoverage}
        onToggleCoverage={() => setShowCoverage((v) => !v)}
        showRoads={showRoads}
        onToggleRoads={() => setShowRoads((v) => !v)}
        isSearching={isSearching}
        jobStatusText={statusText}
        onSubmitSearch={handleSearch}
      />

      <section className="min-h-[380px] lg:h-full">
        <GeoMap
          region={activeRegion}
          coverage={coverage}
          roads={roads}
          candidates={job?.candidates || []}
          gazetteerHits={job?.gazetteer_hits || []}
          focusGazetteer={focusGazetteer}
          onFocusGazetteer={setFocusGazetteer}
          selectedCandidateId={selectedCandidateId}
          onSelectCandidate={(c) => setSelectedCandidateId(c.id)}
          drawMode={drawMode}
          customPoints={customPoints}
          onAddPolygonPoint={handleAddPolygonPoint}
          showCoverage={showCoverage}
          showRoads={showRoads}
        />
      </section>

      <section className="min-h-[360px] lg:h-full lg:overflow-hidden">
        <CandidateList
          job={job}
          selectedCandidateId={selectedCandidateId}
          onSelectCandidate={(c) => setSelectedCandidateId(c.id)}
          onOpenCompare={(c) => setCompareCandidate(c)}
          onFeedback={handleFeedback}
          onFocusGazetteer={setFocusGazetteer}
        />
      </section>

      <CompareModal
        queryImageUrl={job?.query_image_url || ""}
        candidate={compareCandidate}
        onClose={() => setCompareCandidate(null)}
      />
    </main>
  );
}
