# 06 — Piloto: Teresina, Piauí (Região Central e Eixo Frei Serafim / Leste)

## Delimitação da área piloto

A primeira versão operacional do **GeoLocate AI** tem como foco **Teresina–PI**, priorizando a faixa urbana de maior densidade viária, diversidade arquitetônica e cobertura de fontes abertas:

- **Polígono / BBox piloto principal (`teresina-centro-leste`):**
  - **Sul / Norte (`lat`):** `-5.1150` a `-5.0550`
  - **Oeste / Leste (`lon`):** `-42.8350` a `-42.7600`
  - **Abrangência:** Centro Histórico, Av. Frei Serafim, Ponte Estaiada Mestre João Isidoro França, Cabral, Ilhotas, Fátima, Jóquei e Ininga (eixo Av. Raul Lopes / Av. João XXIII / Av. Nossa Senhora de Fátima).
- **Município completo (`teresina-full`):**
  - **Sul / Norte (`lat`):** `-5.1900` a `-4.9800`
  - **Oeste / Leste (`lon`):** `-42.8800` a `-42.7000`

---

## Configuração de GPU local (RTX 3060 — 12 GB VRAM)

Para rodar o pipeline completo em GPU local sem estourar 12 GB de VRAM:

| Componente | Modelo padrão | Precisão / Alocação |
|---|---|---|
| **Visão estrutural** | `facebook/dinov2-base` (768-d) | `float16` em CUDA (~0,4 GB VRAM) |
| **Visão semântica** | `google/siglip-base-patch16-384` (768-d) | `float16` em CUDA (~0,8 GB VRAM) |
| **OCR auxiliar** | `rapidocr-onnxruntime` | CPU/ONNX leve (~50 MB RAM) |
| **Re-ranker multimodal (VLM)** | `Qwen/Qwen3-VL-2B-Instruct` | `bfloat16` em CUDA (~4,5–5,5 GB VRAM) ou endpoint OpenAI-compatível (`vLLM` / `llama.cpp`) |

> **Gestão de memória na RTX 3060:** Em inferência simultânea no mesmo processo, `DINOv2` + `SigLIP` + `Qwen3-VL-2B-Instruct` consomem aproximadamente 6–7,5 GB de VRAM (com imagens de entrada limitadas a `max_pixels` controlado). Se necessário liberar VRAM para um VLM maior (ex.: `Qwen3-VL-4B-Instruct` em 4-bit), o extrator pode mover temporariamente DINOv2/SigLIP para CPU após extrair o vetor da consulta (`UNLOAD_VISION_AFTER_EXTRACT=true`).

---

## Fontes de dados na região piloto

1. **OpenStreetMap (Overpass API / `.osm.pbf`):** malha viária (`highway`), edifícios (`building`) e endereços de Teresina importados no PostGIS para geocodificação reversa offline.
2. **Mapillary v4:** principal fonte de imagens direcionais de rua quando configurado `MAPILLARY_ACCESS_TOKEN`.
3. **KartaView v2:** fonte complementar para vias percorridas na região.
4. **Wikimedia Commons (Geosearch):** fotografias abertas georreferenciadas (CC BY-SA / domínio público) de marcos, prédios públicos, praças e vias em Teresina — útil como cobertura inicial sem necessidade de chave de API.
5. **Acervo próprio (`backend/scripts/ingest_local`):** ingestão direta de fotos/frames coletados localmente em Teresina (lendo GPS e `GPSImgDirection` do EXIF ou manifesto CSV/JSON).

---

## Comandos rápidos do piloto

```bash
# 1. Subir PostgreSQL + PostGIS e Redis
npm run db:up

# 2. Instalar dependências do backend e frontend
npm run setup

# 3. Popular região de Teresina com dados OSM + fotos abertas iniciais e gerar índice FAISS
npm run bootstrap:teresina

# 4. Iniciar API (FastAPI), Worker (Celery) e Web (Next.js)
npm run dev
```
