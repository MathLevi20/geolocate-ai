import type {
  GazetteerHit,
  GeoJSON,
  HumanLabel,
  NeighborPhoto,
  RegionAnalytics,
  RegionInfo,
  SearchJobResult,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://127.0.0.1:8012";

export function resolveMediaUrl(relativePath: string): string {
  if (relativePath.startsWith("http://") || relativePath.startsWith("https://")) {
    return relativePath;
  }
  return `${API_BASE}${relativePath}`;
}

export async function fetchRegions(): Promise<RegionInfo[]> {
  const res = await fetch(`${API_BASE}/api/regions`, { cache: "no-store" });
  if (!res.ok) throw new Error(`Falha ao carregar regiões (${res.status})`);
  return res.json();
}

export async function fetchRegionAnalytics(slug: string): Promise<RegionAnalytics | null> {
  const res = await fetch(`${API_BASE}/api/regions/${encodeURIComponent(slug)}/analytics`, {
    cache: "no-store",
  });
  if (!res.ok) return null;
  return res.json();
}

export async function fetchRegionRoads(slug: string): Promise<GeoJSON.FeatureCollection> {
  const res = await fetch(`${API_BASE}/api/regions/${encodeURIComponent(slug)}/roads?limit=25000`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Falha ao carregar malha viária (${res.status})`);
  return res.json();
}

export async function fetchCoverage(slug: string): Promise<GeoJSON.FeatureCollection> {
  const res = await fetch(`${API_BASE}/api/regions/${encodeURIComponent(slug)}/coverage?limit=10000`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Falha ao carregar cobertura (${res.status})`);
  return res.json();
}

export async function searchGazetteer(
  regionSlug: string,
  query: string
): Promise<GazetteerHit[]> {
  const params = new URLSearchParams({ region_slug: regionSlug, q: query, limit: "12" });
  const res = await fetch(`${API_BASE}/api/gazetteer/search?${params.toString()}`, {
    cache: "no-store",
  });
  if (!res.ok) return [];
  const data = await res.json();
  return data.results || [];
}

export async function submitSearch(
  file: File,
  regionSlug: string,
  polygon: GeoJSON.Polygon | null
): Promise<{ job_id: string; status: string; region_slug: string }> {
  const form = new FormData();
  form.append("image", file);
  form.append("region_slug", regionSlug);
  if (polygon) {
    form.append("polygon_geojson", JSON.stringify(polygon));
  }
  const res = await fetch(`${API_BASE}/api/search`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || `Erro na busca (${res.status})`);
  }
  return res.json();
}

export async function fetchSearchJob(jobId: string): Promise<SearchJobResult> {
  const res = await fetch(`${API_BASE}/api/search/${encodeURIComponent(jobId)}`, {
    cache: "no-store",
  });
  if (!res.ok) throw new Error(`Falha ao consultar job (${res.status})`);
  return res.json();
}

export async function fetchNeighbors(imageId: number): Promise<NeighborPhoto[]> {
  const res = await fetch(`${API_BASE}/api/candidates/${imageId}/neighbors`, {
    cache: "no-store",
  });
  if (!res.ok) return [];
  const data = await res.json();
  return data.neighbors || [];
}

export async function sendCandidateFeedback(
  jobId: string,
  candidateId: number,
  label: HumanLabel
): Promise<void> {
  const res = await fetch(`${API_BASE}/api/search/${encodeURIComponent(jobId)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ candidate_id: candidateId, label }),
  });
  if (!res.ok) throw new Error(`Falha ao salvar validação (${res.status})`);
}
