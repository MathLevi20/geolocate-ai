# 01 — Produto e Experiência de Uso (Estilo Find Street)

## Conceito de interface

A interface do **GeoLocate AI** é estruturada como uma ferramenta de investigação visual assistida, em que a IA reduz o espaço de busca de uma cidade inteira para **10 hipóteses concretas**, cabendo ao analista confirmar a correspondência final.

---

## Jornada do usuário (Fluxo principal)

```mermaid
flowchart LR
    A["1. Selecionar região no mapa"] --> B["2. Enviar fotografia alvo"]
    B --> C["3. Análise visual e busca regional"]
    C --> D["4. Top-10 candidatos no mapa + lista"]
    D --> E["5. Comparação visual e validação humana"]
```

### Etapa 1 — Seleção de região geográfica
- O usuário define a área de busca no mapa (**MapLibre GL**):
  - Seleção de cidade/área pré-indexada (na v1, a região piloto disponível).
  - Refinamento opcional por **bounding box** ou **polígono desenhado** sobre o mapa.
- A interface exibe o **nível de cobertura disponível** na região selecionada (ex.: áreas com imagens indexadas ou densidade aproximada por quadrícula), evitando falsas expectativas em zonas sem acervo.

### Etapa 2 — Envio da fotografia investigada
- Upload de imagem (JPEG, PNG, WebP).
- **Remoção/ignorar metadados EXIF na entrada** para garantir que a inferência seja puramente visual (e para privacidade).
- Pré-visualização da imagem com opção de recorte simples (crop) caso o usuário queira isolar um edifício ou fachada específica removendo elementos irrelevantes (ex.: pessoas em primeiro plano).

### Etapa 3 — Processamento e progresso
- Como o pipeline envolve extração de embeddings (DINOv2 + SigLIP), OCR opcional, busca regional FAISS (Top-100) e re-ranking multimodal (Qwen3-VL), a consulta é executada de forma assíncrona via job (Celery + Redis) com feedback de etapa na UI:
  1. Extraindo características visuais
  2. Filtrando e buscando na região (Top-100)
  3. Reclassificando melhores correspondências (Top-10)

### Etapa 4 — Apresentação dos 10 locais candidatos
A tela de resultados divide-se em três painéis coordenados:

1. **Imagem investigada (referência fixa):** sempre visível para comparação direta.
2. **Lista ranqueada (1 a 10):**
   - Posição no ranking (`#1` a `#10`).
   - Miniatura da imagem de referência do banco.
   - Endereço aproximado / logradouro (via dados OSM).
   - Coordenadas (`lat`, `lon`) copiáveis com um clique.
   - **Score de similaridade** (com rótulo claro de que é um índice relativo de ordenação, não probabilidade).
   - Evidências destacadas pelo re-ranking (ex.: *"fachada de 3 pavimentos, cobertura metálica, poste duplo e inclinação da via compatíveis"*).
   - Origem, data da captura e atribuição da imagem de referência (ex.: Mapillary / KartaView / Acervo próprio).
3. **Mapa interativo (MapLibre GL):**
   - Marcadores numerados `#1` a `#10` sincronizados com a lista.
   - Indicador de direção da câmera (`heading` / cone de visão), quando disponível nos metadados da imagem de referência.
   - Camada base cartográfica (OSM/vetorial) e alternância opcional para imagem aérea/satélite externa quando configurada.

### Etapa 5 — Validação humana (Side-by-Side)
Ao selecionar qualquer candidato `#1`–`#10`:
- Abre-se a comparação **lado a lado** (ou slider/zoom sincronizado) entre a **fotografia investigada** e a **imagem de referência georreferenciada**.
- O usuário pode marcar cada candidato com um status de triagem investigativa:
  - `Confirmado` (local validado)
  - `Plausível / Em análise`
  - `Descartado`
- Quando disponível, o usuário pode navegar para **frames adjacentes da mesma sequência viária** (ex.: foto anterior/posterior da rua) para confirmar esquinas, prédios vizinhos e sentido da via.

---

## Regras de transparência e UX

- **Aviso permanente na tela de resultados:**
  > *"Os candidatos são ordenados por similaridade visual dentro da região selecionada. Scores altos não garantem correspondência exata nem representam probabilidade estatística. Valide os elementos arquitetônicos, viários e cartográficos antes de concluir."*
- **Rastreabilidade de fonte:** Toda imagem exibida nos resultados deve manter os metadados de proveniência (fonte, ID externo, data de captura e licença/atribuição exigida).
