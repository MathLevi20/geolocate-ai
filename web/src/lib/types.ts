export interface RegionInfo {
  id: number;
  slug: string;
  name: string;
  city: string;
  state: string;
  country: string;
  bbox: [number, number, number, number];
  boundary_geojson: GeoJSON.Polygon;
  status: string;
  image_count: number;
  faiss_count: number;
  osm_roads_count: number;
  osm_buildings_count: number;
  gazetteer_count?: number;
  source_counts?: Record<string, number>;
}

export interface RegionAnalytics {
  region_slug: string;
  image_count: number;
  source_counts: Record<string, number>;
  ocr_indexed_count: number;
  gazetteer_counts: Record<string, number>;
  gazetteer_total: number;
  total_named_streets: number;
  covered_named_streets: number;
  street_coverage_pct: number;
}

export interface GazetteerHit {
  id: number;
  source: string;
  kind: string;
  name: string | null;
  street: string | null;
  housenumber: string | null;
  suburb: string | null;
  cep: string | null;
  display_label: string;
  lat: number;
  lon: number;
  score: number;
  matched_term?: string;
}

export type HumanLabel = "confirmed" | "plausible" | "rejected";

export interface SearchCandidateItem {
  id: number;
  rank: number;
  reference_image_id: number;
  lat: number;
  lon: number;
  heading_deg: number | null;
  address: string;
  vector_score: number;
  rerank_score: number;
  final_score: number;
  cluster_size: number;
  shared_elements: string[];
  rationale: string;
  human_label: HumanLabel | null;
  source: string;
  title: string | null;
  ocr_text?: string | null;
  captured_at: string | null;
  license_code: string;
  attribution: string;
  image_url: string;
  sequence_id: string | null;
}

export interface SearchJobResult {
  job_id: string;
  status: "queued" | "extracting" | "retrieving" | "reranking" | "done" | "failed";
  stage_detail: string | null;
  error_message: string | null;
  disclaimer: string;
  query_image_url: string;
  query_ocr_text: string | null;
  gazetteer_hits?: GazetteerHit[];
  total_candidates_scanned: number;
  reranker_used: string | null;
  latency_ms: number | null;
  candidates: SearchCandidateItem[];
}

export interface NeighborPhoto {
  reference_image_id: number;
  lat: number;
  lon: number;
  heading_deg: number | null;
  distance_m: number;
  source: string;
  title: string | null;
  attribution: string;
  image_url: string;
  is_current: boolean;
}

export namespace GeoJSON {
  export interface Polygon {
    type: "Polygon";
    coordinates: number[][][];
  }
  export interface FeatureCollection {
    type: "FeatureCollection";
    features: Array<{
      type: "Feature";
      geometry: { type: "Point" | "LineString"; coordinates: unknown };
      properties: Record<string, unknown>;
    }>;
  }
}
