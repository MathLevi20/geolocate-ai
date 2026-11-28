# GeoLocate AI — Piloto Teresina (PI)

Sistema de geolocalização visual em nível de rua e edifício inspirado no fluxo do *Raven – Find Street*, configurado para o piloto em **Teresina, Piauí**.

## Arquitetura implementada

- **API (`backend/app`):** Python + FastAPI, upload com remoção de EXIF, jobs de busca, endpoints de cobertura e feedback humano.
- **Visão & GPU (`backend/app/ml`):** Extração combinada **DINOv2** (`facebook/dinov2-base`) + **SigLIP** (`google/siglip-base-patch16-384`), OCR auxiliar (`RapidOCR`), índice vetorial **FAISS** (`IndexIDMap2`), Geo-NMS e re-ranking multimodal com **Qwen3-VL** (`Qwen/Qwen3-VL-2B-Instruct`) ou endpoint OpenAI-compatível.
- **Banco geográfico (`PostgreSQL + PostGIS`):** Regiões, imagens georreferenciadas com proveniência/licença, malha viária/edifícios do OpenStreetMap e geocodificação reversa local.
- **Assíncrono (`Celery + Redis`):** Fila de busca e ingestão (com modo `SYNC_EXECUTION=true` para desenvolvimento rápido em processo único).
- **Frontend (`web/`):** Next.js + MapLibre GL com seleção de região/polígono em Teresina, upload sem EXIF, lista dos Top-10 candidatos, comparação lado a lado e validação humana.

> **Aviso de interpretação:** O score de similaridade ordena candidatos visualmente próximos dentro da região selecionada e **não representa probabilidade de acerto**. A validação humana é obrigatória.

## Documentação completa

- [Visão Geral e Índice](docs/README.md)
- [01 — Produto e UX](docs/01-produto-e-ux.md)
- [02 — Arquitetura e Pipeline](docs/02-arquitetura-e-pipeline.md)
- [03 — Banco de Imagens e Dados](docs/03-banco-de-imagens-e-dados.md)
- [04 — Modelos e Re-ranking](docs/04-modelos-e-reranking.md)
- [05 — Roadmap do MVP (v1)](docs/05-roadmap-mvp.md)
- [06 — Piloto: Teresina, Piauí](docs/06-piloto-teresina.md)
- [ADR 0001 — Arquitetura e Stack Base](docs/adr/0001-arquitetura-e-stack-base.md)
