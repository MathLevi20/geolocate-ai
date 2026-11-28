# 02 — Arquitetura e Pipeline do Sistema

## Visão geral dos 5 estágios

O GeoLocate AI separa claramente o **pipeline offline/assíncrono de ingestão** (construção do banco georreferenciado) do **pipeline online de geolocalização** (consulta por uma fotografia desconhecida).

```mermaid
flowchart TB
    subgraph Online ["Pipeline de Consulta (Online)"]
        direction TB
        U["1. Fotografia Investigada (sem EXIF/GPS)"] --> F["2. Extração de Características<br/>DINOv2 + SigLIP + OCR auxiliar"]
        F --> R["3. Busca Regional<br/>Filtro espacial PostGIS + FAISS (Top-100)"]
        R --> RR["4. Re-ranking Multimodal<br/>Qwen3-VL + sinais geométricos/texto"]
        RR --> OUT["5. Resultado Top-10<br/>Endereço + Coordenadas + Imagem Ref + Mapa"]
    end

    subgraph Offline ["Pipeline de Ingestão (Assíncrono / Celery)"]
        direction TB
        SRC["Fontes: Mapillary, KartaView, OSM, Próprias"] --> ING["Normalização, deduplicação espacial/heading<br/>e checagem de licença"]
        ING --> EXT["Extração batch DINOv2 + SigLIP + OCR"]
        EXT --> DB[("PostgreSQL + PostGIS")]
        EXT --> IDX[("Índices Vetoriais FAISS<br/>(por região/partição)")]
    end

    DB -. metadados e filtro geométrico .-> R
    IDX -. vetores L2-normalizados .-> R
```

---

## Detalhamento das 5 etapas de consulta

### 1. Fotografia investigada (Entrada)
- Recebe imagem via `multipart/form-data` no FastAPI.
- Remove metadados EXIF, valida formato, resolução mínima/máxima e gera hash SHA-256 para rastreabilidade da sessão.
- Armazena temporariamente (ou em storage controlado com TTL) para ser acessada pelos workers de inferência e exibida na comparação lado a lado.
- Recebe junto o recorte geográfico obrigatório: `region_id` e/ou GeoJSON (`Polygon` / `bbox`).

### 2. Extração de características
- **DINOv2** (ex.: ViT-B/14 ou ViT-L/14): gera embedding estrutural voltado a geometria de fachadas, texturas urbanas, proporções de rua, postes, calçadas e vegetação, com boa robustez a variações de texto.
- **SigLIP**: gera embedding semântico alinhado a conceitos visuais amplos (tipo de edificação, ambiente urbano/suburbano, sinalização regional, clima/iluminação).
- **Descritor combinado da consulta**: vetores normalizados em L2 para busca por produto interno / cosseno no FAISS.
- **OCR auxiliar (opcional/condicional)**: extrai textos visíveis (nomes de estabelecimentos, placas de rua, outdoors) quando presentes, usados como sinal complementar no re-ranking ou filtro textual sobre atributos OSM — **nunca como pré-requisito** para a busca funcionar.

### 3. Busca regional (Recuperação Top-100)
- **Filtro geográfico primeiro ou acoplado:**
  - A região selecionada pelo usuário é resolvida em **PostgreSQL + PostGIS** (`ST_Within` / `ST_Intersects` sobre `geom` indexado com GiST).
  - Na v1 (cidade única/região delimitada), o índice FAISS da região contém apenas vetores daquela cidade, permitindo busca direta em milissegundos; caso o usuário desenhe um sub-polígono menor, aplicamos:
    1. Recuperação via `IDSelector` (quando o subconjunto de IDs PostGIS for suficientemente seletivo) **ou**
    2. Over-fetch no FAISS (ex.: `k = 500`) seguido de interseção imediata com o polígono no PostGIS até completar os **100 candidatos válidos na área**.
- A busca retorna os **100 candidatos iniciais** ordenados por similaridade vetorial (fusão ponderada DINOv2 + SigLIP).

### 4. Re-ranking (Top-100 -> Top-10)
A busca vetorial global captura bem aparência geral, mas pode confundir ruas visualmente parecidas ou ângulos invertidos. O estágio de re-ranking refina os 100 candidatos:

1. **Deduplicação espacial de candidatos muito próximos:** evita que 10 frames consecutivos da mesma sequência de câmera (a 3 metros um do outro) ocupem todas as 10 posições. Agrupam-se candidatos num raio configurável (ex.: 20–30 m com heading semelhante), mantendo o melhor representante do cluster e preservando diversidade geográfica nos Top-10.
2. **Verificação multimodal (Qwen3-VL):** compara em lotes/pares a imagem investigada contra os principais candidatos (ex.: top-30 a top-100 após agrupamento espacial, conforme orçamento de latência/GPU), avaliando:
   - elementos arquitetônicos compartilhados (janelas, marquises, telhados, muros, postes);
   - coerência de perspectiva e layout da via (largura, calçada, inclinação, arborização);
   - consistência de textos/placas detectados;
   - justificativa textual concisa para exibir ao investigador humano.
3. **Pontuação final de similaridade:** combina score vetorial (DINOv2 + SigLIP), consistência OCR (quando aplicável) e score de verificação do re-ranker em uma escala normalizada (`0–100`), acompanhada do aviso de que **não é probabilidade**.

### 5. Resultado e validação humana
- Enriquecimento dos Top-10 com:
  - Endereço/logradouro mais próximo via PostGIS + base OSM local (`ST_DWithin` sobre vias/endereços);
  - Coordenadas `(lat, lon)`, `heading` da câmera, data da foto e fonte/licença;
  - URL assinada ou proxy da imagem de referência e sequência vizinha (se permitida pelos termos da fonte).
- Entrega ao frontend Next.js + MapLibre GL.

---

## Topologia de serviços

```
┌───────────────────────────┐
│   Frontend (Next.js)      │
│   + MapLibre GL           │
└─────────────┬─────────────┘
              │ HTTP / JSON (REST)
              ▼
┌───────────────────────────┐       ┌───────────────────────────┐
│   API (FastAPI)           │◄─────►│  PostgreSQL + PostGIS     │
│   Upload, Geo-filtros,    │       │  Metadados, geometrias,   │
│   Status de jobs          │       │  OSM ruas/edifícios       │
└──────┬──────────────┬─────┘       └───────────────────────────┘
       │              │
       │ Enfileira    │ Consulta vetorial (ou serviço dedicado)
       ▼              ▼
┌─────────────┐  ┌─────────────────────────────────────────────┐
│   Redis     │  │  Inference / Retrieval Workers (Celery)     │
│   Broker +  │  │  • Extração DINOv2 + SigLIP + OCR           │
│   Results   │  │  • Índice FAISS em memória / mmap           │
└─────────────┘  │  • Re-ranking Qwen3-VL (GPU)                │
                 └─────────────────────────────────────────────┘
```

### Observação sobre GPU e execução local
- Na v1, o carregamento de **DINOv2 + SigLIP** e **Qwen3-VL** deve ocorrer em worker dedicado (ou microserviço de inferência), evitando duplicar pesos de modelo por worker HTTP do FastAPI.
- Em desenvolvimento local com VRAM limitada, o worker pode:
  - manter DINOv2 + SigLIP residentes (leve/rápido) para ingestão e retrieval;
  - executar Qwen3-VL quantizado (ex.: AWQ/GGUF/4-bit via vLLM ou Transformers) sob demanda no estágio de re-ranking, limitando o número de pares comparados (ex.: top-25 ou top-40 pós-agrupamento espacial) para manter latência aceitável.

---

## Contratos iniciais da API (Rascunho v1)

| Método & Rota | Descrição |
|---|---|
| `GET /health` | Status da API, PostGIS, Redis e índice FAISS carregado |
| `GET /regions` | Lista regiões disponíveis para busca, bounding box e estatísticas de cobertura |
| `POST /search` | Recebe imagem + `region_id` / polígono GeoJSON; cria job de geolocalização e retorna `job_id` |
| `GET /search/{job_id}` | Retorna status (`queued`, `extracting`, `retrieving`, `reranking`, `done`, `failed`) e resultados Top-10 quando concluído |
| `GET /candidates/{image_id}/neighbors` | Retorna frames próximos da mesma rua/sequência para validação humana |
| `POST /search/{job_id}/feedback` | Registra validação humana (`confirmed`, `plausible`, `rejected`) para auditoria e melhoria contínua |
