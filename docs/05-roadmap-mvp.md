# 05 — Estratégia e Roadmap do MVP (v1)

## Princípio da v1: profundidade em uma região antes de amplitude

Tentar indexar um país ou estado inteiro na primeira versão dilui a cobertura, encarece infraestrutura e mascara falhas do pipeline. A estratégia da v1 é **dominar uma única cidade e uma região delimitada** onde seja possível medir precisão real metro a metro.

---

## Fases de construção

### Fase 0 — Escolha da região piloto e auditoria de cobertura
- Selecionar **1 cidade / polígono delimitado** (ex.: centro expandido ou bairro comercial/residencial denso com ~10–30 km²).
- Auditar densidade de imagens disponíveis no **Mapillary** e **KartaView** + completude dos dados do **OpenStreetMap** (ruas, nomes e edifícios).
- Mapear áreas cegas para eventual complemento com **coleta própria**.
- Validar requisitos de licença e atribuição das fontes escolhidas.

### Fase 1 — Infraestrutura de dados e ingestão
- Subir ambiente local com **PostgreSQL + PostGIS** e **Redis**.
- Importar extrato regional do **OpenStreetMap** (`osm_roads`, `osm_buildings`, limites da região).
- Implementar pipeline **Celery** de ingestão de imagens georreferenciadas (Mapillary/KartaView/próprias) com:
  - validação de qualidade e remoção de imagens inválidas;
  - subamostragem espaço-angular (evitar excesso de frames idênticos);
  - extração em batch de **DINOv2 + SigLIP** (+ OCR auxiliar);
  - construção e versionamento do índice **FAISS**.

### Fase 2 — API de busca e Re-ranking
- Implementar serviço **FastAPI** com endpoints `/regions`, `/search`, `/search/{job_id}` e `/candidates/{image_id}/neighbors`.
- Implementar **busca híbrida regional** (FAISS Top-100 + filtro geográfico PostGIS + Geo-NMS).
- Integrar **Qwen3-VL** no worker de re-ranking com saída estruturada (score relativo + elementos compartilhados + justificativa).
- Implementar geocodificação reversa local via PostGIS/OSM para devolver endereço legível em cada candidato.

### Fase 3 — Frontend estilo Find Street
- Criar aplicação **Next.js** com **MapLibre GL**:
  - seletor/desenho de região sobre o mapa;
  - upload de foto (remoção de EXIF no cliente e no servidor);
  - acompanhamento de status do job;
  - lista Top-10 sincronizada com marcadores no mapa (incluindo cone de `heading`);
  - modal/painel de comparação **lado a lado** + navegação em frames vizinhos da sequência + botões de validação humana (`Confirmado`, `Plausível`, `Descartado`);
  - aviso explícito de que o score não é probabilidade de acerto.

### Fase 4 — Benchmark e ajuste fino
- Montar dataset de avaliação com fotos independentes tiradas na área piloto (especialmente sem placas/números).
- Medir `Recall@1`, `Recall@10` (a 25 m, 50 m, 100 m) e erro mediano.
- Calibrar pesos DINOv2 vs. SigLIP, raio do Geo-NMS e prompt/quantidade de candidatos avaliados pelo Qwen3-VL.

---

## Critérios de pronto da v1

- [ ] Região piloto com acervo georreferenciado indexado, deduplicado e com proveniência/licença registrada.
- [ ] Pipeline end-to-end funcional: foto sem EXIF -> Top-100 regional -> re-ranking -> Top-10 com endereço, coordenadas, imagem de referência e mapa.
- [ ] Interface funcional permitindo seleção de região, visualização comparativa e validação humana.
- [ ] Métricas de baseline medidas em conjunto de validação local documentadas (sem extrapolar precisão garantida).
