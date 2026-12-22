"""Ingestion does the slow work (reading, parsing) without the write lock and without piling files up in memory."""

import sqlite3
import tracemalloc

import pytest


@pytest.fixture
def db(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database

    database = open_index_database(tmp_path / "index.db")
    database.run_migrations()
    yield database
    database.close()


@pytest.fixture
def writes_while_parsing(tmp_path, monkeypatch):
    """Make every parse try to write to index.db from another connection, without waiting for a lock."""
    from personal_intelligence_engine.index import ingest

    outcomes = []
    real_parse = ingest._parse_bytes

    def parse(data, scanned):
        other = sqlite3.connect(tmp_path / "index.db", timeout=0)
        try:
            other.execute("INSERT INTO sources (kind, name, root) VALUES ('folder', ?, '/x');", (f"o{len(outcomes)}",))
            other.commit()
            outcomes.append("ok")
        except sqlite3.OperationalError as exc:
            outcomes.append(str(exc))
        finally:
            other.close()
        return real_parse(data, scanned)

    monkeypatch.setattr(ingest, "_parse_bytes", parse)
    return outcomes


def _ingest(db, root):
    from personal_intelligence_engine.index.ingest import ingest_folder

    return ingest_folder(db, root, source_name="notas", stability_seconds=0)


def test_other_connections_can_write_while_a_file_is_parsed(db, tmp_path, writes_while_parsing):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("# A\n\nPrimeira versão.\n", encoding="utf-8")
    (root / "b.md").write_text("# B\n\nConteúdo repetido.\n", encoding="utf-8")
    (root / "c.md").write_text("# B\n\nConteúdo repetido.\n", encoding="utf-8")
    _ingest(db, root)  # new files, one of them a duplicate
    new_files = len(writes_while_parsing)

    (root / "a.md").write_text("# A\n\nSegunda versão, mais longa.\n", encoding="utf-8")
    (root / "b.md").unlink()
    _ingest(db, root)  # an updated file and a duplicate promoted to canonical

    assert new_files == 3
    assert writes_while_parsing == ["ok"] * 5
    active = db.fetchall("SELECT rel_path FROM documents WHERE status = 'active' ORDER BY rel_path;")
    assert [row["rel_path"] for row in active] == ["a.md", "c.md"]


def test_new_files_are_not_all_kept_in_memory(db, tmp_path, monkeypatch):
    from personal_intelligence_engine.index.parsers import pdf

    def fail(data, *, filename):
        raise pdf.DocumentParseError("synthetic")

    monkeypatch.setattr(pdf, "parse_pdf", fail)
    root = tmp_path / "docs"
    root.mkdir()
    size = 2_000_000
    for i in range(12):
        (root / f"{i:02}.pdf").write_bytes(bytes([i]) * size)

    tracemalloc.start()
    try:
        stats = _ingest(db, root)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert stats.added == 12
    assert peak < 4 * size


def test_new_file_removed_during_the_run_does_not_stop_it(db, tmp_path, monkeypatch):
    from personal_intelligence_engine.index import ingest

    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("# A\n\nPrimeiro.\n", encoding="utf-8")
    (root / "b.md").write_text("# B\n\nSegundo.\n", encoding="utf-8")
    real_parse = ingest._parse_bytes

    def parse(data, scanned):
        (root / "b.md").unlink(missing_ok=True)
        return real_parse(data, scanned)

    monkeypatch.setattr(ingest, "_parse_bytes", parse)

    stats = _ingest(db, root)

    assert (stats.added, stats.deferred) == (1, 1)
    assert [row["rel_path"] for row in db.fetchall("SELECT rel_path FROM documents;")] == ["a.md"]
