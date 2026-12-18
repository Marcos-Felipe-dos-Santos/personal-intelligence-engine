"""Folder ingestion into index.db: incremental, reconciling moves, deletes and duplicates."""

import os
import re

import pytest
from click.testing import CliRunner

pytestmark = pytest.mark.xfail(strict=True, reason="index ingestion does not exist yet")

LONG = "\n\n".join(f"Parágrafo {i}. " + "texto de exemplo sobre o homelab. " * 15 for i in range(10))


@pytest.fixture
def db(tmp_path):
    from personal_intelligence_engine.index.database import open_index_database

    database = open_index_database(tmp_path / "index.db")
    database.run_migrations()
    yield database
    database.close()


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "Projetos").mkdir(parents=True)
    (root / "Projetos" / "pie.md").write_text("# PIE\n\nDecidi usar SQLite.\n", encoding="utf-8")
    (root / "diario.txt").write_text("Dia calmo no homelab.\n", encoding="utf-8")
    return root


def _ingest(db, root):
    from personal_intelligence_engine.index.ingest import ingest_folder

    return ingest_folder(db, root, source_name="notas", stability_seconds=0)


def _docs(db) -> dict[str, dict]:
    rows = db.fetchall("SELECT * FROM documents ORDER BY id;")
    return {row["rel_path"]: dict(row) for row in rows}


def _chunk_ids(db, doc_id: int) -> list[int]:
    return [r["id"] for r in db.fetchall("SELECT id FROM chunks WHERE document_id = ? ORDER BY ordinal;", (doc_id,))]


def test_ingest_indexes_markdown_and_text(db, vault):
    stats = _ingest(db, vault)
    docs = _docs(db)

    assert stats.added == 2
    assert set(docs) == {"Projetos/pie.md", "diario.txt"}
    assert docs["Projetos/pie.md"]["title"] == "PIE"
    assert docs["Projetos/pie.md"]["mime"] == "text/markdown"
    hits = db.fetchall("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'sqlite';")
    assert len(hits) == 1


def test_ingest_is_idempotent(db, vault):
    _ingest(db, vault)
    stats = _ingest(db, vault)

    assert (stats.added, stats.updated, stats.moved, stats.deleted) == (0, 0, 0, 0)
    assert db.fetchone("SELECT COUNT(*) AS n FROM ingest_runs WHERE status = 'ok';")["n"] == 2


def test_ingest_updates_changed_file(db, vault):
    _ingest(db, vault)
    note = vault / "diario.txt"
    note.write_text("Dia agitado: restauração do backup.\n", encoding="utf-8")
    os.utime(note, ns=(note.stat().st_atime_ns, note.stat().st_mtime_ns + 5_000_000_000))

    stats = _ingest(db, vault)

    assert stats.updated == 1
    assert db.fetchall("SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH 'restauracao';")


def test_ingest_detects_move_by_hash(db, vault):
    _ingest(db, vault)
    before = _docs(db)["Projetos/pie.md"]
    chunk_ids = _chunk_ids(db, before["id"])
    (vault / "Arquivo").mkdir()
    (vault / "Projetos" / "pie.md").rename(vault / "Arquivo" / "pie.md")

    stats = _ingest(db, vault)
    after = _docs(db)

    assert stats.moved == 1
    assert "Projetos/pie.md" not in after
    assert after["Arquivo/pie.md"]["id"] == before["id"]
    assert _chunk_ids(db, before["id"]) == chunk_ids


def test_ingest_marks_deleted_files(db, vault):
    _ingest(db, vault)
    (vault / "diario.txt").unlink()

    stats = _ingest(db, vault)
    doc = _docs(db)["diario.txt"]

    assert stats.deleted == 1
    assert doc["status"] == "deleted"
    assert doc["deleted_at"] is not None
    assert _chunk_ids(db, doc["id"]) == []


def test_ingest_reactivates_tombstone_on_same_path(db, vault):
    _ingest(db, vault)
    original_id = _docs(db)["diario.txt"]["id"]
    (vault / "diario.txt").unlink()
    _ingest(db, vault)
    (vault / "diario.txt").write_text("Voltou com outro conteúdo.\n", encoding="utf-8")

    _ingest(db, vault)
    doc = _docs(db)["diario.txt"]

    assert doc["id"] == original_id
    assert doc["status"] == "active"
    assert doc["deleted_at"] is None
    assert _chunk_ids(db, original_id)


def test_ingest_marks_duplicates_and_promotes_when_canonical_deleted(db, vault):
    (vault / "copia.md").write_text((vault / "Projetos" / "pie.md").read_text(encoding="utf-8"), encoding="utf-8")
    _ingest(db, vault)
    docs = _docs(db)
    canonical, copy = docs["Projetos/pie.md"], docs["copia.md"]

    assert canonical["status"] == "active"
    assert copy["status"] == "duplicate"
    assert copy["duplicate_of"] == canonical["id"]
    assert _chunk_ids(db, copy["id"]) == []

    (vault / "Projetos" / "pie.md").unlink()
    _ingest(db, vault)
    docs = _docs(db)

    assert docs["copia.md"]["status"] == "active"
    assert docs["copia.md"]["duplicate_of"] is None
    assert _chunk_ids(db, copy["id"])


def test_ingest_ignores_syncthing_obsidian_dotfiles_and_pieignore(db, vault):
    for name in [
        "nota.sync-conflict-20261218-120000-ABCDEFG.md",
        ".syncthing.nota.md.tmp",
        "~syncthing~nota.md.tmp",
        ".oculto.md",
        "imagem.png",
        "rascunhos/privado.md",
        ".obsidian/workspace.md",
        ".stversions/antigo.md",
    ]:
        path = vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("ignorar", encoding="utf-8")
    (vault / ".pieignore").write_text("# privado\nrascunhos/\n", encoding="utf-8")

    _ingest(db, vault)

    assert set(_docs(db)) == {"Projetos/pie.md", "diario.txt"}


@pytest.mark.skipif(os.name != "posix", reason="symlinks need privileges on Windows")
def test_ingest_rejects_symlink_escape(db, vault, tmp_path):
    outside = tmp_path / "fora"
    outside.mkdir()
    (outside / "segredo.md").write_text("não indexar", encoding="utf-8")
    (vault / "link.md").symlink_to(outside / "segredo.md")
    (vault / "pasta-link").symlink_to(outside, target_is_directory=True)

    _ingest(db, vault)

    assert set(_docs(db)) == {"Projetos/pie.md", "diario.txt"}


def test_ingest_skips_unstable_and_oversized_files(db, vault):
    from personal_intelligence_engine.index.ingest import ingest_folder

    (vault / "grande.txt").write_text("x" * 2000, encoding="utf-8")
    stats = ingest_folder(db, vault, source_name="notas", stability_seconds=0, max_bytes=1000)
    assert "grande.txt" not in _docs(db)
    assert stats.skipped == 1

    (vault / "novo.md").write_text("recém salvo", encoding="utf-8")
    ingest_folder(db, vault, source_name="notas", stability_seconds=3600)
    assert "novo.md" not in _docs(db)


def test_rechunk_preserves_chunk_ids_of_unchanged_ordinals(db, vault):
    note = vault / "longo.md"
    note.write_text(f"# Longo\n\n{LONG}\n", encoding="utf-8")
    _ingest(db, vault)
    doc_id = _docs(db)["longo.md"]["id"]
    before = _chunk_ids(db, doc_id)
    assert len(before) > 2

    note.write_text(f"# Longo\n\n{LONG}\n\nParágrafo final novo.\n", encoding="utf-8")
    os.utime(note, ns=(note.stat().st_atime_ns, note.stat().st_mtime_ns + 5_000_000_000))
    _ingest(db, vault)

    after = _chunk_ids(db, doc_id)
    assert after[: len(before) - 1] == before[:-1]


def test_cli_index_ingest_and_stats(monkeypatch, tmp_path, vault):
    from personal_intelligence_engine.app.cli.commands import cli

    monkeypatch.setenv("PIE_HOME", str(tmp_path / "home"))
    runner = CliRunner()

    result = runner.invoke(cli, ["index", "ingest", str(vault), "--source", "notas", "--stability-seconds", "0"])
    assert result.exit_code == 0, result.output
    assert re.search(r"added:\s+2", result.output)
    assert (tmp_path / "home" / "index.db").exists()

    stats = runner.invoke(cli, ["index", "stats"])
    assert stats.exit_code == 0, stats.output
    assert "notas" in stats.output
    assert re.search(r"active documents:\s+2", stats.output)
