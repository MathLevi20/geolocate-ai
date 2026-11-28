# 03 — Banco de Imagens Georreferenciadas e Dados Espaciais

O componente mais determinante do projeto não é a interface nem o LLM: é a **qualidade, densidade, cobertura angular e legalidade do acervo georreferenciado**. Sem uma imagem de referência suficientemente próxima em posição e ângulo, nenhum pipeline de recuperação consegue localizar uma rua com precisão métrica.

---

## Fontes de dados investigadas

| Fonte | Utilidade no GeoLocate AI | Pontos de atenção e restrições |
|---|---|---|
| **Mapillary** | Principal fonte aberta de fotografias em nível de rua com `lat`, `lon`, `compass_angle` (heading), sequência e data de captura. | API v4 exige token e respeitar rate limits. Imagens majoritariamente sob **CC BY-SA 4.0** (exige atribuição do autor/Mapillary e verificação de termos de uso para indexação/caching local vs. hotlink). |
| **OpenStreetMap (OSM)** | Base cartográfica: malha viária, nomes de ruas, footprints de edifícios, POIs, numeração e geocodificação reversa local. | Licença **ODbL** (atribuição obrigatória `© OpenStreetMap contributors`). Ideal para baixar extratos regionais (`.osm.pbf`) e importar no PostGIS sem depender de chamadas externas durante buscas. |
| **KartaView** | Fonte complementar de imagens viárias georreferenciadas para cobrir trechos ausentes no Mapillary. | Cobertura desigual por cidade; conferir termos da API, licença das imagens e disponibilidade contínua de URLs. |
| **Imagens próprias** | Construção de cobertura regional controlada (coleta própria com câmera/smartphone + GPS + bússola/IMU ou vídeo extraído por distância). | Resolve buracos de cobertura em áreas prioritárias e dá controle total de licença, resolução, ângulos laterais (não só eixo da pista) e periodicidade. |

---

## Desafios específicos de dados em nível de rua

1. **Viés de câmera veicular (dashcam):** Mapillary e KartaView têm maioria de fotos tiradas **ao longo do eixo da via** (olhando para frente), enquanto fotografias investigadas por usuários frequentemente olham **perpendicularmente para fachadas de edifícios**.
   - **Mitigação:** priorizar panoramas 360° (quando presentes, gerando recortes virtuais em múltiplos headings: 0°, 90°, 180°, 270°) e complementar zonas críticas com coleta própria apontada para fachadas.
2. **Redundância extrema em sequências de vídeo:** um carro a 30 km/h gera dezenas de frames quase idênticos no mesmo quarteirão.
   - **Mitigação na ingestão:** aplicar **subamostragem espaço-angular** — por exemplo, manter no máximo 1 frame a cada `5–10 metros` para uma mesma faixa de `heading` (±20°), reduzindo custo de índice e evitando poluir o Top-100.
3. **Qualidade e oclusão:** descartar ou penalizar imagens noturnas sem visibilidade, borrão extremo (motion blur), chuva no para-brisa ou câmera apontada para o painel do carro.

---

## Modelagem de dados (PostgreSQL + PostGIS)

### Tabelas principais (Proposta v1)

#### 1. `regions`
Delimita as áreas disponíveis no sistema (na v1, a cidade/zona piloto).
- `id` (UUID / slug, PK)
- `name` (TEXT)
- `boundary` (`GEOMETRY(MultiPolygon, 4326)`) — índice GiST
- `status` (`active`, `ingesting`, `archived`)
- `created_at` (TIMESTAMPTZ)

#### 2. `reference_images`
Registro unitário de cada imagem (ou recorte direcional de panorama) indexada.
- `id` (BIGINT, PK) — usado diretamente como `vector_id` no FAISS (`IndexIDMap`)
- `region_id` (FK -> `regions.id`)
- `source` (`mapillary`, `kartaview`, `own`)
- `external_id` (TEXT, nullable)
- `sequence_id` (TEXT, nullable) — permite navegar frames vizinhos na validação humana
- `location` (`GEOMETRY(Point, 4326)`) — índice GiST
- `heading_deg` (REAL, nullable, `0..360`)
- `fov_deg` (REAL, nullable)
- `is_pano_crop` (BOOLEAN)
- `captured_at` (TIMESTAMPTZ, nullable)
- `license_code` (TEXT) — ex.: `CC-BY-SA-4.0`, `PROPRIETARY`
- `attribution` (TEXT)
- `storage_uri` (TEXT) — caminho local/object storage (ou URL controlada conforme política da fonte)
- `quality_score` (REAL, nullable)
- `ocr_text` (TEXT, nullable)
- `created_at` (TIMESTAMPTZ)

#### 3. `osm_roads` e `osm_buildings` (importados do extrato OSM regional)
- `osm_id` (BIGINT)
- `name` (TEXT)
- `highway` / `building` (TEXT)
- `addr_street`, `addr_housenumber`, `suburb` (TEXT)
- `geom` (`GEOMETRY(..., 4326)`) — índice GiST
- **Uso:** geocodificação reversa rápida offline (`ST_DWithin` na consulta dos Top-10) e enriquecimento de contexto (nome da rua, bairro, esquina próxima).

#### 4. `search_jobs` e `search_candidates`
Auditoria das buscas realizadas e registro da validação humana.
- `search_jobs`: `id`, `region_id`, `query_polygon`, `query_image_hash`, `status`, `created_at`, `completed_at`.
- `search_candidates`: `job_id`, `rank` (1..10), `reference_image_id`, `vector_score`, `rerank_score`, `final_score`, `rationale`, `human_label` (`confirmed`, `plausible`, `rejected`, nullable).

---

## Organização do índice vetorial (FAISS)

Para a v1 em uma cidade/região delimitada (ex.: 50 mil a 500 mil imagens/recortes):
- **Concatenação normalizada ou índice duplo:**
  - Opção A (simples e eficaz para v1): gerar embedding DINOv2 (L2-normalizado) e SigLIP (L2-normalizado), concatenar com pesos `(α * v_dino, β * v_siglip)` e re-normalizar L2, usando um único índice `FAISS` (`IndexIDMap2(IndexFlatIP)` até ~200k vetores; `IndexIVFPQ` ou `IndexHNSWFlat` acima disso).
  - Opção B (flexível): dois índices separados (`faiss_dino`, `faiss_siglip`) com fusão de scores (RRF ou soma ponderada) antes do re-ranking.
- **Mapeamento de IDs:** usar `reference_images.id` como chave do FAISS garante correspondência direta `FAISS <-> PostGIS` sem tabelas de tradução frágeis.
- **Versionamento de índice:** cada reconstrução do índice gera um artefato versionado (`index_v{timestamp}.faiss` + manifesto de modelo/dimensão), garantindo que consultas nunca usem um índice gerado por versão diferente do extrator de embeddings.
