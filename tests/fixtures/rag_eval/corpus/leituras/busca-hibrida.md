# Busca híbrida

BM25 é forte para termos exatos; embeddings ajudam quando a pergunta usa outras palavras.
A fusão por RRF soma 1/(60 + posição) de cada lista e não precisa calibrar escalas.
Avaliar com recall@5 e MRR antes de adotar.
