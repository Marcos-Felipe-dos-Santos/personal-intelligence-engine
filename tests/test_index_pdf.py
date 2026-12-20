"""PDF ingestion: text per page with 'p. N' sections; scanned, broken or unparseable PDFs are recorded, not fatal."""

import builtins
import json

import pytest

pytestmark = pytest.mark.xfail(reason="PDF parsing not implemented yet (PR 20)", strict=True)


def make_pdf(pages: list[str], title: str | None = None) -> bytes:
    """A minimal valid PDF with one line of Helvetica text per page (empty string = page without text)."""
    objects: list[bytes] = []
    kids = []
    first_page = 4
    for index, _ in enumerate(pages):
        kids.append(f"{first_page + 2 * index} 0 R")
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index, text in enumerate(pages):
        content_id = first_page + 2 * index + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode()
        )
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("cp1252") if text else b""
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    info_id = None
    if title:
        objects.append(f"<< /Title ({title}) >>".encode("cp1252"))
        info_id = len(objects)

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    trailer = f"<< /Size {len(objects) + 1} /Root 1 0 R"
    if info_id:
        trailer += f" /Info {info_id} 0 R"
    out += f"trailer\n{trailer} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.fixture
def db(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database

    database = open_index_database(tmp_path / "index.db")
    database.run_migrations()
    yield database
    database.close()


def _ingest(db, root):
    from personal_intelligence_engine.index.ingest import ingest_folder

    return ingest_folder(db, root, source_name="docs", stability_seconds=0)


def _doc(db, rel_path):
    return dict(db.fetchone("SELECT * FROM documents WHERE rel_path = ?;", (rel_path,)))


def test_parse_pdf_keeps_pages_as_sections():
    pytest.importorskip("pypdf")
    from personal_intelligence_engine.index.parsers.pdf import parse_pdf

    from personal_intelligence_engine.index.chunking import chunk_document

    parsed = parse_pdf(
        make_pdf(["Contrato de aluguel", "", "Clausula de reajuste anual"], title="Contrato"), filename="c.pdf"
    )

    assert parsed.title == "Contrato"
    assert parsed.meta["pages"] == 3
    assert [s[0] for s in parsed.sections] == ["p. 1", "p. 3"]
    chunks = chunk_document(parsed)
    assert [c.heading_path for c in chunks] == ["p. 1", "p. 3"]
    for chunk in chunks:
        assert parsed.text[chunk.char_start : chunk.char_end] == chunk.text
    assert "reajuste" in chunks[1].text


def test_ingest_indexes_pdf_and_search_cites_the_page(db, tmp_path):
    pytest.importorskip("pypdf")
    from personal_intelligence_engine.index.search import search_docs

    root = tmp_path / "docs"
    root.mkdir()
    (root / "contrato.pdf").write_bytes(make_pdf(["Contrato de aluguel", "Clausula de reajuste anual"]))

    stats = _ingest(db, root)

    assert stats.added == 1
    doc = _doc(db, "contrato.pdf")
    assert (doc["mime"], doc["status"], doc["title"]) == ("application/pdf", "active", "contrato")
    hit = search_docs(db.connection, "reajuste").hits[0]
    assert (hit.rel_path, hit.heading_path) == ("contrato.pdf", "p. 2")


def test_pdf_without_text_is_skipped_and_not_reparsed(db, tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    from personal_intelligence_engine.index.parsers import pdf as pdf_module

    root = tmp_path / "docs"
    root.mkdir()
    (root / "digitalizado.pdf").write_bytes(make_pdf(["", ""]))

    _ingest(db, root)
    doc = _doc(db, "digitalizado.pdf")
    assert doc["status"] == "skipped"
    assert doc["error"].startswith("no_text")
    assert db.fetchone("SELECT COUNT(*) AS n FROM chunks;")["n"] == 0

    calls = []
    monkeypatch.setattr(pdf_module, "parse_pdf", lambda *a, **k: calls.append(1))
    _ingest(db, root)
    assert calls == []


def test_broken_pdf_is_recorded_as_error_and_the_run_goes_on(db, tmp_path):
    pytest.importorskip("pypdf")
    root = tmp_path / "docs"
    root.mkdir()
    (root / "quebrado.pdf").write_bytes(b"%PDF-1.4\nisto nao e um pdf de verdade")
    (root / "nota.md").write_text("# Nota\n\nTexto normal.\n", encoding="utf-8")

    stats = _ingest(db, root)

    assert stats.errors == 1
    assert _doc(db, "quebrado.pdf")["status"] == "error"
    assert _doc(db, "nota.md")["status"] == "active"
    run = db.fetchone("SELECT status, errors FROM ingest_runs ORDER BY id DESC LIMIT 1;")
    assert (run["status"], run["errors"]) == ("ok", 1)


def test_pdf_waits_for_the_extra_and_is_indexed_once_it_is_installed(db, tmp_path, monkeypatch):
    pytest.importorskip("pypdf")
    root = tmp_path / "docs"
    root.mkdir()
    (root / "contrato.pdf").write_bytes(make_pdf(["Contrato de aluguel"]))
    real_import = builtins.__import__

    def no_pypdf(name, *args, **kwargs):
        if name == "pypdf" or name.startswith("pypdf."):
            raise ImportError("No module named 'pypdf'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pypdf)
    _ingest(db, root)
    doc = _doc(db, "contrato.pdf")
    assert doc["status"] == "skipped"
    assert doc["error"].startswith("missing_parser")

    monkeypatch.setattr(builtins, "__import__", real_import)
    _ingest(db, root)
    assert _doc(db, "contrato.pdf")["status"] == "active"
    assert json.loads(_doc(db, "contrato.pdf")["meta_json"])["pages"] == 1


def test_pdf_size_limit_is_separate_from_text_limit(tmp_path):
    from personal_intelligence_engine.index.sources.folder import DEFAULT_MAX_PDF_BYTES, scan_folder

    root = tmp_path / "docs"
    root.mkdir()
    (root / "grande.pdf").write_bytes(b"%PDF" + b"0" * 2000)
    (root / "grande.txt").write_bytes(b"a" * 2000)

    scan = scan_folder(root, max_bytes=1000, max_pdf_bytes=5000, stability_seconds=0)

    assert set(scan.files) == {"grande.pdf"}
    assert scan.skipped == 1
    assert DEFAULT_MAX_PDF_BYTES == 50 * 1024 * 1024
