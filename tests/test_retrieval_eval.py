"""Retrieval evaluation: synthetic pt-BR corpus, recall@5 and MRR for LIKE vs FTS5."""

import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
from click.testing import CliRunner

_REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures" / "rag_eval"
CORPUS = FIXTURES / "corpus"
QUESTIONS = FIXTURES / "questions.json"

_missing = pytest.mark.xfail(reason="retrieval evaluation not implemented yet (PR 14)", strict=True)


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def test_synthetic_questions_are_well_formed():
    """Guards the fixture: categories are balanced and each one tests what its name says."""
    payload = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    questions = payload["questions"]
    assert len(questions) == 30
    assert len({q["id"] for q in questions}) == 30
    counts = {}
    for q in questions:
        counts[q["category"]] = counts.get(q["category"], 0) + 1
        for rel_path in q["expected"]:
            assert (CORPUS / rel_path).is_file(), rel_path
        text = (CORPUS / q["expected"][0]).read_text(encoding="utf-8")
        doc_words = {_fold(w) for w in re.findall(r"\w+", text)}
        terms = [_fold(w) for w in re.findall(r"\w+", q["query"])]
        present = [t in doc_words for t in terms]
        if q["category"] in ("lexical", "accent"):
            assert all(present), q["id"]
        if q["category"] == "accent":
            assert q["query"] not in text, q["id"]
        if q["category"] == "paraphrase":
            assert not all(present), q["id"]
    assert counts == {"lexical": 10, "accent": 10, "paraphrase": 10}
    assert len(list(CORPUS.rglob("*.*"))) == 40


@_missing
def test_metrics():
    from personal_intelligence_engine.index.evaluation import mrr_at, recall_at

    ranks = [1, 3, 6, None]
    assert recall_at(ranks, 5) == 0.5
    assert mrr_at(ranks, 10) == pytest.approx((1 + 1 / 3 + 1 / 6) / 4)
    assert mrr_at(ranks, 5) == pytest.approx((1 + 1 / 3) / 4)
    assert recall_at([], 5) == 0.0


@_missing
def test_load_questions_rejects_malformed_files(tmp_path):
    from personal_intelligence_engine.index.evaluation import load_questions

    assert len(load_questions(QUESTIONS)) == 30
    bad = tmp_path / "bad.json"
    for payload in (
        {"version": 2, "questions": []},
        {"version": 1, "questions": [{"id": "x", "category": "lexical", "query": "a"}]},
        {"version": 1, "questions": [{"id": "x", "category": "lexical", "query": "a", "expected": []}]},
        {"version": 1, "questions": [{"id": "x", "category": "c", "query": "a", "expected": ["d.md"]}] * 2},
    ):
        bad.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(ValueError):
            load_questions(bad)


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    from personal_intelligence_engine.index.evaluation import evaluate_corpus, load_questions

    return evaluate_corpus(CORPUS, load_questions(QUESTIONS), work_dir=tmp_path_factory.mktemp("eval"))


@_missing
def test_fts_meets_the_floor_on_lexical_and_accent_questions(report):
    fts = report.methods["fts"]
    assert fts.by_category["lexical"].recall >= 0.8
    assert fts.by_category["accent"].recall >= 0.8
    assert fts.overall.count == 30


@_missing
def test_fts_beats_like_where_accents_differ(report):
    like, fts = report.methods["like"], report.methods["fts"]
    assert like.by_category["accent"].recall < fts.by_category["accent"].recall
    assert fts.overall.recall >= like.overall.recall
    assert fts.overall.mrr >= like.overall.mrr
    assert len(fts.ranks) == 30
    assert fts.latency_ms_p95 >= fts.latency_ms_p50 >= 0


@_missing
def test_report_serializes_to_json(report):
    data = json.loads(json.dumps(report.as_dict()))
    assert set(data["methods"]) == {"like", "fts"}
    assert {"recall", "mrr", "count"} <= set(data["methods"]["fts"]["overall"])
    assert data["k"] == 5
    assert data["mrr_k"] == 10


@_missing
def test_evaluation_module_does_not_import_the_journal_app():
    code = (
        "import sys, personal_intelligence_engine.index.evaluation; "
        "print(sorted(m for m in sys.modules if m.startswith('personal_intelligence_engine.app')))"
    )
    env = {**os.environ, "PYTHON_DOTENV_DISABLED": "1", "PYTHONPATH": str(_REPO_ROOT)}
    completed = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, check=True)
    assert completed.stdout.strip() == "[]"


@_missing
def test_cli_evaluate_retrieval_on_a_corpus(monkeypatch, tmp_path):
    from personal_intelligence_engine.app.cli.commands import cli

    home = tmp_path / "home"
    monkeypatch.setenv("PIE_HOME", str(home))
    runner = CliRunner()

    result = runner.invoke(cli, ["evaluate", "retrieval", str(QUESTIONS), "--corpus", str(CORPUS)])

    assert result.exit_code == 0, result.output
    assert re.search(r"fts\s+lexical\s+10\s+1\.00", result.output)
    assert "like" in result.output
    assert "p95" in result.output
    # The temporary index is removed and the real one is never created.
    assert not (home / "index.db").exists()
    assert not any(home.rglob("*.db")) if home.exists() else True

    as_json = runner.invoke(cli, ["evaluate", "retrieval", str(QUESTIONS), "--corpus", str(CORPUS), "--json"])
    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.output)["methods"]["fts"]["overall"]["count"] == 30

    no_index = runner.invoke(cli, ["evaluate", "retrieval", str(QUESTIONS)])
    assert no_index.exit_code != 0
    assert "No index yet" in no_index.output
