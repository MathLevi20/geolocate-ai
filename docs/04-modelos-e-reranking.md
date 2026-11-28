# 04 — Modelos de Visão, Extração e Re-ranking

## Papel complementar de cada modelo

Nenhum modelo isolado resolve bem geolocalização em nível de rua e edifício. A arquitetura combina três famílias complementares:

| Componente | Modelo sugerido | O que captura bem | Limitações isoladas |
|---|---|---|---|
| **Visão estrutural** | **DINOv2** (ex.: ViT-B/14 ou ViT-L/14) | Geometria de fachadas, texturas de pavimento, padrão de janelas, postes, arborização e estrutura da cena. | Pouca compreensão semântica de textos/placas ou contexto textual de estabelecimentos. |
| **Visão semântica** | **SigLIP** (ex.: SO400M / ViT-B/L) | Semântica global da cena (tipo de comércio, estilo arquitetônico regional, clima, iluminação, mobiliário urbano). | Menos preciso que DINOv2 para detalhes geométricos finos quando fachadas pertencem à mesma categoria semântica. |
| **OCR auxiliar** | Engine leve (ex.: PaddleOCR / EasyOCR ou extração via VLM) | Placas de rua, letreiros de lojas, numeração predial e sinalização quando visíveis e legíveis. | Ausente na maioria das cenas desafiadoras; suscetível a movimento, baixa resolução e mudanças de comércio. |
| **Re-ranker multimodal** | **Qwen3-VL** | Comparação par-a-par detalhada (imagem consulta vs. candidata), checagem de invariância a perspectiva/veículos e geração de justificativa legível. | Custo computacional alto para rodar em milhares de imagens (por isso atua apenas pós-retrieval). |

---

## Fluxo de extração e busca (Retrieval)

### 1. Pré-processamento da imagem
- Remover EXIF (orientação aplicada antes de descartar metadados para não rotacionar erroneamente a foto).
- Tratar razões de aspecto extremas (ex.: fotos panorâmicas ou verticais de celular) com resize/crop padronizado exigido por DINOv2 e SigLIP.
- Opcionalmente extrair um **multi-crop** na consulta (imagem inteira + crop central/arquitetônico) para mitigar pessoas, carros próximos ou céu em excesso.

### 2. Fusão de embeddings na busca FAISS (Top-100)
Para cada imagem $I$:
- $v_{\text{dino}}(I) \in \mathbb{R}^{d_1}$, normalizado em $L_2$.
- $v_{\text{siglip}}(I) \in \mathbb{R}^{d_2}$, normalizado em $L_2$.

A similaridade inicial combina ambos os sinais:

$$S_{\text{vec}}(q, c) = w_d \cdot \langle v_{\text{dino}}(q), v_{\text{dino}}(c) \rangle + w_s \cdot \langle v_{\text{siglip}}(q), v_{\text{siglip}}(c) \rangle$$

Os pesos iniciais $(w_d, w_s)$ (ex.: $0{,}60$ DINOv2 / $0{,}40$ SigLIP) devem ser calibrados empiricamente sobre o conjunto de validação local da cidade piloto.

---

## Estratégia de Re-ranking (Top-100 -> Top-10)

Rodar o **Qwen3-VL** em 100 pares individuais por consulta pode ser caro em latência dependendo da GPU local. Para manter o fluxo interativo viável:

1. **Agrupamento espaço-angular (Geo-NMS):**
   - Dos Top-100 retornados pelo FAISS, agrupar imagens a menos de `25 m` de distância e com diferença de `heading` menor que `35°`, preservando o candidato de maior $S_{\text{vec}}$ por cluster e guardando o tamanho do cluster como sinal auxiliar de consenso (*quantos frames vizinhos também bateram com a consulta*).
   - Isso normalmente reduz 100 frames redundantes para ~25–45 pontos distintos na cidade.

2. **Re-ranking em dois estágios (quando necessário):**
   - **Estágio A (rápido):** Consenso espacial + verificação OCR aproximada (fuzzy match de tokens de texto entre consulta e metadado `ocr_text` / atributos OSM próximos).
   - **Estágio B (Qwen3-VL):** Recebe a fotografia investigada e cada candidata selecionada (ex.: Top-25 a Top-40 pós-Geo-NMS), avaliando explicitamente:
     - **Elementos compartilhados:** fachada, janelas, marquise, muro, telhado, calçada, fiação, árvores fixas.
     - **Elementos ignoráveis (ruído):** carros estacionados, pedestres, sombras, horário do dia, clima.
     - **Saída estruturada (JSON):** `match_confidence_0_100`, `shared_elements[]`, `conflicts[]`, `short_rationale`.

3. **Score final de exibição:**
   - Combinação determinística entre $S_{\text{vec}}$, consenso de cluster, sinal OCR (se houver) e `match_confidence_0_100` do Qwen3-VL.
   - Exibido apenas para **ordenação relativa** dos Top-10, acompanhado do alerta de que **não equivale a probabilidade de acerto**.

---

## Protocolo de avaliação offline (Antes de expandir o acervo)

Não confiar em percepção subjetiva de alguns exemplos. Definir um **benchmark interno da região piloto** com fotografias reais de validação (incluindo fotos de celular tiradas em ângulos e horários distintos das fotos do Mapillary/KartaView):

- **Subconjuntos obrigatórios:**
  1. *Com texto/placa visível* (caso fácil/médio).
  2. *Sem placas, foco em arquitetura/esquina* (caso alvo principal).
  3. *Ângulo perpendicular ao eixo da rua* (teste de generalização de perspectiva).
  4. *Condição adversa* (noite, chuva, mudança sazonal).
- **Métricas principais:**
  - `Recall@1`, `Recall@5`, `Recall@10` com tolerâncias espaciais de **25 m**, **50 m** e **100 m**.
  - **Erro mediano de localização** do candidato `#1` e do melhor candidato entre os Top-10 (`Best-of-10`).
  - **Latência p50 / p95** por etapa (extração, FAISS+PostGIS, re-ranking Qwen3-VL).
