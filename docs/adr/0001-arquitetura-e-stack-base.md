# ADR 0001 — Arquitetura e Stack Base do GeoLocate AI

- **Status:** Proposto
- **Data:** 2026-11-24
- **Contexto:** Construção de sistema próprio de geolocalização visual em nível de rua e edifício (*GeoLocate AI*), inspirado no fluxo do *Raven – Find Street*.

---

## Contexto e problema

Sistemas baseados apenas em LLM/VLM direto sobre uma imagem tendem a acertar no máximo país, idioma ou cidade aproximada, mas **não conseguem localizar uma rua ou edifício específico** sem consultar um índice visual georreferenciado da região.

O produto precisa:
1. Receber uma fotografia sem metadados/EXIF dentro de uma região delimitada;
2. Compará-la contra milhares ou centenas de milhares de imagens georreferenciadas da área;
3. Recuperar candidatos com baixa latência e reclassificá-los com verificação semântica/estrutural;
4. Exibir os Top-10 candidatos em mapa interativo com imagem de referência, endereço e validação humana;
5. Funcionar em ambiente de desenvolvimento local com caminho claro de evolução para produção.

---

## Decisões

### 1. Arquitetura em duas etapas: Retrieval Vetorial + Re-ranking Multimodal
- **Recuperação inicial (Top-100):** **DINOv2 + SigLIP** indexados em **FAISS**, combinados com filtros geográficos no **PostgreSQL + PostGIS**.
- **Re-ranking (Top-10):** Agrupamento espaço-angular (Geo-NMS) seguido de verificação com **Qwen3-VL** (e OCR como sinal auxiliar).
- **Por quê:** Modelos de embedding permitem buscar entre centenas de milhares de imagens em milissegundos, enquanto o VLM (Qwen3-VL) é forte para comparar detalhes finos entre pares de imagens, mas inviável em escala direta sobre todo o acervo.
- **Descartado:** Usar apenas VLM/LLM sem banco vetorial (não escala nem localiza rua específica sem pistas textuais óbvias); usar apenas embeddings globais sem re-ranking (sofre com ruas visualmente repetitivas e mudanças de ângulo).

### 2. Backend em Python + FastAPI com processamento assíncrono via Celery + Redis
- **Por quê:** Ecossistema nativo para PyTorch, FAISS, DINOv2, SigLIP, Qwen3-VL e pipelines geoespaciais; Celery + Redis isolam inferência pesada em GPU e ingestão em batch do ciclo HTTP da API.
- **Descartado:** Executar extração e re-ranking síncronos dentro dos workers HTTP (causaria timeouts e duplicação de modelos em memória).

### 3. PostgreSQL + PostGIS como fonte de verdade espacial e de proveniência
- **Por quê:** Consultas espaciais maduras (`ST_Within`, `ST_DWithin`, índices GiST), armazenamento conjunto dos extratos do **OpenStreetMap** (ruas, edifícios, endereços) e rastreamento rigoroso de licenças/atribuições de fontes como Mapillary e KartaView.
- **FAISS inicial:** Mantido inicialmente para busca vetorial de alta velocidade em memória/mmap por região, usando o ID primário da tabela `reference_images` no PostGIS. Caso o sistema cresça para múltiplas regiões simultâneas e atualização em tempo real, o desacoplamento permite migrar futuramente para `pgvector` ou banco vetorial dedicado (ex.: Qdrant) sem alterar o contrato da API.

### 4. Frontend em Next.js + MapLibre GL
- **Por quê:** **MapLibre GL** é open-source, suporta estilos vetoriais baseados em OSM, polígonos de seleção de região, marcadores customizados com cone de orientação (`heading`) e boa performance sem lock-in proprietário de mapas. **Next.js** oferece estrutura sólida para painéis comparativos, gerenciamento de estado de busca e evolução web em produção.

---

## Consequências e riscos aceitos

- **Qualidade dependente do acervo:** A arquitetura não garante precisão métrica universal; zonas com baixa cobertura no Mapillary/KartaView exigirão coleta de imagens próprias.
- **Custo de GPU no re-ranking:** O uso de Qwen3-VL exige ajuste cuidadoso do número de candidatos reclassificados (e quantização em ambiente local) para manter o tempo de resposta utilizável.
- **Conformidade de licenças:** O pipeline de ingestão precisa registrar obrigatoriamente `source`, `license_code` e `attribution` para cada imagem exibida ao usuário.
