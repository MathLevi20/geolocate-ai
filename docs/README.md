# GeoLocate AI — Documentação Técnica

> **Status:** Proposta de arquitetura e especificação da v1 (MVP)  
> **Nome provisório:** GeoLocate AI  
> **Referência funcional:** Fluxo de geolocalização visual em nível de rua e edifício inspirado no *Raven – Find Street* (antigo GeoSpy)

---

## Objetivo

O **GeoLocate AI** tem como objetivo localizar, em **nível de rua e edifício**, onde uma fotografia foi tirada dentro de uma **região geográfica previamente delimitada**, mesmo quando a imagem não contém metadados EXIF/GPS, placas legíveis ou numeração predial evidente.

Ao contrário de classificadores genéricos de cidade ou país, o sistema opera por **recuperação visual georreferenciada (Image Retrieval) + re-ranking multimodal**, devolvendo os **10 locais candidatos mais semelhantes** com endereço, coordenadas, imagem de referência e mapa interativo para **validação humana**.

> [!IMPORTANT]
> **Natureza do score de similaridade:** Assim como explicitado no Raven, o score retornado pelo GeoLocate AI representa uma medida relativa de similaridade entre a imagem consultada e o acervo indexado — **não representa a probabilidade real de acerto**. Todos os candidatos exigem verificação e validação humana.

---

## Limites e premissas críticas

1. **Dependência do acervo de referência:** A acurácia espacial (chegar a dezenas ou poucos metros) não é garantida apenas pelo modelo. Ela depende diretamente de cobertura geográfica, densidade de pontos, diversidade de ângulos (heading), qualidade e atualização do banco de imagens da região.
2. **Mudança temporal e de perspectiva:** Alterações em fachadas, vegetação, clima, iluminação, veículos estacionados ou ângulo da câmera impactam a similaridade visual.
3. **Licenciamento e uso de dados:** Fontes externas (Mapillary, OpenStreetMap, KartaView) possuem licenças, atribuições obrigatórias e termos de API específicos que devem ser respeitados na ingestão, armazenamento e exibição.

---

## Índice da documentação

| Documento | Escopo |
|---|---|
| [01 — Produto e UX](01-produto-e-ux.md) | Fluxo Find Street, seleção de região, upload sem metadados, exibição Top-10 e validação humana |
| [02 — Arquitetura e Pipeline](02-arquitetura-e-pipeline.md) | Arquitetura em 5 etapas, fluxo de inferência e ingestão, serviços e contratos internos |
| [03 — Banco de Imagens e Dados](03-banco-de-imagens-e-dados.md) | Fontes (Mapillary, OSM, KartaView, acervo próprio), licenças, schema PostgreSQL/PostGIS e FAISS |
| [04 — Modelos e Re-ranking](04-modelos-e-reranking.md) | Extração de features (DINOv2, SigLIP, OCR), re-ranking (Qwen3-VL) e protocolo de avaliação |
| [05 — Roadmap do MVP (v1)](05-roadmap-mvp.md) | Estratégia de início em 1 cidade/região delimitada, fases de entrega e critérios de aceite |
| [ADR 0001 — Arquitetura e Stack Base](adr/0001-arquitetura-e-stack-base.md) | Registro das decisões tecnológicas (FastAPI, DINOv2, SigLIP, Qwen3-VL, FAISS, PostGIS, Celery, Next.js, MapLibre GL) |

---

## Visão rápida da stack

| Camada | Tecnologia | Papel principal |
|---|---|---|
| **API** | Python + FastAPI | Orquestração de consultas, upload, validação e contratos REST |
| **Visão / Embeddings** | DINOv2 + SigLIP | Representação visual estrutural (geometria/fachada) e semântica |
| **Modelo multimodal** | Qwen3-VL | Re-ranking dos candidatos, verificação de elementos compartilhados e explicabilidade |
| **Vetorização** | FAISS | Busca vetorial por similaridade (Top-100 inicial dentro da região) |
| **Banco geográfico** | PostgreSQL + PostGIS | Armazenamento de metadados, geometrias, filtros espaciais e proveniência |
| **Processamento assíncrono** | Celery + Redis | Ingestão de imagens, extração de embeddings, indexação e jobs de re-ranking |
| **Mapa** | MapLibre GL | Seleção de região (BBox/polígono) e inspeção espacial dos Top-10 |
| **Frontend** | Next.js | Interface estilo *Find Street* com comparação visual e validação humana |
