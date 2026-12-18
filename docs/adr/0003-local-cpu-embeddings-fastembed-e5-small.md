# ADR-0003: Embeddings locais em CPU com FastEmbed e multilingual-e5-small

- Status: Proposta (condicionada ao resultado da avaliação, ADR-0004)
- Data: 2026-12-18

## Contexto
Os embeddings só entram se a avaliação mostrar que o FTS5 não basta. O hardware tem CPU com AVX2, 16 GB de RAM e nenhuma GPU, e o conteúdo é majoritariamente pt-BR.

- FastEmbed 0.10.0 (ONNX Runtime) exige Python ≥ 3.11. O PIE passa a exigir ≥ 3.13 (Python do Debian 13); o `onnxruntime` 1.32 não tem wheels para 3.15.
- `intfloat/multilingual-e5-small` (384 dimensões) não está na lista embutida do FastEmbed. Precisa ser registrado com `TextEmbedding.add_custom_model(..., pooling=MEAN, normalization=True, dim=384, model_file="onnx/model.onnx")`.
- O FastEmbed não adiciona os prefixos `query: `/`passage: `.

## Decisão
- Modelo padrão: `multilingual-e5-small`, registrado como modelo custom, configurável por variável de ambiente.
- Os prefixos são aplicados pelo PIE e guardados em `embedding_models`.
- O modelo vai em cache em `$PIE_HOME/models`, é baixado só por `pie models fetch` e carregado depois com `local_files_only=True`. O sha256 do ONNX fica registrado e é conferido na carga.
- Padrão de `threads=2` e batch de 32.
- O indexador roda como processo oneshot: o modelo sai da memória quando o processo termina.
- Vetores ficam como BLOB float32 numa tabela comum, endereçados por `(chunk_hash, model_id)` para sobreviver a re-chunk e move, com busca por força bruta em numpy atrás de uma interface `VectorStore`. O sqlite-vec (0.1.9, pré-1.0, exige carregar extensão) é alternativa a adotar só se a medição pedir.

## Consequências
- Sem rede em runtime e reprodutível pelo hash.
- Compatível com o piso 3.13 do projeto; suporte a Python 3.15 depende de wheels do `onnxruntime`.
- Reindexar ao trocar de modelo: nova linha em `embedding_models` e reembedding incremental.

## Alternativas
- `paraphrase-multilingual-MiniLM-L12-v2` (embutido, 384 dimensões): modelo de paráfrase simétrica com limite de 128 tokens. Fica como fallback.
- `multilingual-e5-large` (1024 dimensões, 2,24 GB): pesado demais para a CPU do servidor.
- sqlite-vec desde o início: dependência pré-1.0 e mais um ponto de falha (carga de extensão), sem ganho mensurável no volume esperado.
