"""Document index: normalization, parsers and chunking (no database)."""

import pytest

pytestmark = pytest.mark.xfail(strict=True, reason="index package does not exist yet")

LONG_PARAGRAPH = " ".join(f"Frase numero {i} sobre o homelab e a ação de backup noturno." for i in range(120))


def _markdown_doc() -> str:
    return (
        "---\r\n"
        "title: Arquitetura do PIE\r\n"
        "tags: [pie, homelab]\r\n"
        "aliases:\r\n"
        "  - PIE core\r\n"
        "---\r\n"
        "# Visão geral\r\n"
        "\r\n"
        "O PIE usa SQLite. Veja [[Decisões|as decisões]] e [[Roadmap#Fase 2]].\r\n"
        "\r\n"
        "## Banco\r\n"
        "\r\n"
        f"{LONG_PARAGRAPH}\r\n"
        "\r\n"
        "```python\r\n"
        "# isto não é um título\r\n"
        "print('ok')\r\n"
        "```\r\n"
        "\r\n"
        "## Busca\r\n"
        "\r\n"
        "FTS5 com remove_diacritics.\r\n"
    )


def test_normalize_text_nfc_newlines_and_bom():
    from personal_intelligence_engine.index.normalize import NORM_VERSION, normalize_text

    raw = "\ufeffa\u0301\r\nlinha\rfim"
    assert normalize_text(raw) == "á\nlinha\nfim"
    assert NORM_VERSION == 1


def test_decode_prefers_utf8_and_falls_back_to_cp1252():
    from personal_intelligence_engine.index.parsers.text import decode_bytes

    assert decode_bytes("ação".encode()) == ("ação", "utf-8")
    assert decode_bytes("ação".encode("cp1252")) == ("ação", "cp1252")
    text, encoding = decode_bytes(b"\x81\xff")
    assert encoding == "latin-1"
    assert len(text) == 2


def test_markdown_frontmatter_goes_to_meta():
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    doc = parse_markdown(_markdown_doc(), filename="arquitetura.md")

    assert doc.title == "Arquitetura do PIE"
    assert doc.meta["tags"] == ["pie", "homelab"]
    assert doc.meta["aliases"] == ["PIE core"]
    assert doc.text.startswith("---\ntitle:")
    assert doc.text[doc.body_start :].startswith("# Visão geral")


def test_markdown_title_falls_back_to_h1_then_filename():
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    assert parse_markdown("texto\n\n# Primeiro título\n", filename="x.md").title == "Primeiro título"
    assert parse_markdown("sem título", filename="notas-da-semana.md").title == "notas-da-semana"


def test_wikilinks_recorded_and_kept_verbatim():
    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    doc = parse_markdown(_markdown_doc(), filename="arquitetura.md")
    chunks = chunk_document(doc)

    assert doc.meta["links"] == ["Decisões", "Roadmap"]
    assert any("[[Decisões|as decisões]]" in chunk.text for chunk in chunks)


def test_chunk_offsets_slice_normalized_text():
    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown
    from personal_intelligence_engine.index.parsers.text import parse_text

    docs = [parse_markdown(_markdown_doc(), filename="a.md"), parse_text("um\r\n\r\ndois " * 400, filename="b.txt")]
    for doc in docs:
        chunks = chunk_document(doc)
        assert chunks
        for chunk in chunks:
            assert chunk.text == doc.text[chunk.char_start : chunk.char_end]
            assert chunk.char_start >= doc.body_start


def test_chunks_respect_max_tokens():
    from personal_intelligence_engine.index.chunking import MAX_TOKENS, chunk_document, estimate_tokens
    from personal_intelligence_engine.index.parsers.text import parse_text

    giant_sentence = "palavra " * 3000
    doc = parse_text(f"{LONG_PARAGRAPH}\n\n{giant_sentence}\n\nfim.", filename="longo.txt")
    chunks = chunk_document(doc)

    assert len(chunks) > 3
    assert all(estimate_tokens(chunk.text) <= MAX_TOKENS for chunk in chunks)
    assert all(chunk.token_estimate == estimate_tokens(chunk.text) for chunk in chunks)


def test_heading_path_tracks_nesting_and_ignores_code_fences():
    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    chunks = chunk_document(parse_markdown(_markdown_doc(), filename="a.md"))
    paths = [chunk.heading_path for chunk in chunks]

    assert "Visão geral" in paths
    assert "Visão geral > Banco" in paths
    assert "Visão geral > Busca" in paths
    assert not any("isto não é um título" in path for path in paths)


def test_overlap_only_when_a_section_is_split():
    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    chunks = chunk_document(parse_markdown(_markdown_doc(), filename="a.md"))
    banco = [c for c in chunks if c.heading_path == "Visão geral > Banco"]
    others = [c for c in chunks if c.heading_path != "Visão geral > Banco"]

    assert len(banco) > 1
    assert any(later.char_start < earlier.char_end for earlier, later in zip(banco, banco[1:], strict=False))
    ordered = sorted(others, key=lambda c: c.char_start)
    assert all(b.char_start >= a.char_end for a, b in zip(ordered, ordered[1:], strict=False))


def test_chunk_ordinals_are_sequential_and_hashed():
    import hashlib

    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    chunks = chunk_document(parse_markdown(_markdown_doc(), filename="a.md"))

    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(c.hash == hashlib.sha256(c.text.encode("utf-8")).hexdigest() for c in chunks)


def test_empty_and_heading_only_documents_produce_no_empty_chunks():
    from personal_intelligence_engine.index.chunking import chunk_document
    from personal_intelligence_engine.index.parsers.markdown import parse_markdown

    assert chunk_document(parse_markdown("", filename="vazio.md")) == []
    assert chunk_document(parse_markdown("# Só título\n\n## Outro\n", filename="t.md")) == []
