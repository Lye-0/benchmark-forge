"""Infrastructure stress fixtures only; never evaluation corpus content."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_japanese import artificial, write_corpus
from typer.testing import CliRunner

from llm_benchmark.api import create_app
from llm_benchmark.cli import app
from llm_benchmark.combined import JAPANESE_ITEMS
from llm_benchmark.domain import SetConfig, canonical
from llm_benchmark.japanese import build_japanese_set, import_corpus
from llm_benchmark.japanese_archive import restore_japanese_archive
from llm_benchmark.japanese_schema import JapaneseConfig, Manifest
from llm_benchmark.sets import build_set
from llm_benchmark.storage import Store


@pytest.mark.parametrize(
    "generators,mode,limit",
    [
        (["math.expression"], "text", 8000),
        (["japanese.unknown"], "text", 8000),
        (["japanese.single_turn"], "text", 10000),
        (["math.expression", "japanese.minimal_pair"], "text", 10000),
        (["japanese.corpus"], "japanese", 11500),
        (["japanese.single_turn"], "code", 8000),
    ],
)
def test_mode_specific_bounds(generators, mode, limit):
    assert SetConfig(generator_ids=generators, count=limit, evaluation_mode=mode).count == limit
    with pytest.raises(ValidationError):
        SetConfig(generator_ids=generators, count=limit + 1, evaluation_mode=mode)


def test_manifest_stays_bounded(tmp_path):
    path = write_corpus(tmp_path / "corpus")
    manifest = json.loads((path / "manifest.json").read_text())
    part = manifest["files"][0]
    manifest["files"] = [{**part, "path": f"part-{i}.jsonl", "count": 100} for i in range(100)]
    assert len(Manifest.model_validate(manifest).files) == 100
    with pytest.raises(ValidationError):
        Manifest.model_validate(
            {**manifest, "files": [*manifest["files"], {**part, "path": "extra.jsonl"}]}
        )
    manifest["files"][0]["count"] = 101
    with pytest.raises(ValidationError):
        Manifest.model_validate(manifest)


def test_10000_logical_11500_inference_storage_restore(tmp_path, monkeypatch):
    # Artificial repetition is intentional software load data, not authored benchmark data.
    counts = dict(zip(JAPANESE_ITEMS, [4000, 3000, 1500, 1500], strict=True))
    rows = [artificial(key.split(".")[1], i) for key, n in counts.items() for i in range(n)]
    path = write_corpus(tmp_path / "artificial", rows)
    db = Store(tmp_path / "source")
    import_corpus(db, path)
    monkeypatch.setattr("llm_benchmark.combined.ensure_repository_corpora", lambda store: None)
    monkeypatch.setattr(
        "llm_benchmark.combined.repository_corpora", lambda: [{"key": "artificial@test"}]
    )
    config = SetConfig(generator_ids=list(JAPANESE_ITEMS), count=10000)
    frozen = build_set(config, db)
    assert frozen.metadata["combined"]["allocations"] == counts
    assert len(frozen.problems) == 11500
    assert frozen.set_hash == build_set(config, db).set_hash
    assert all("PRIVATE_" not in p.public().model_dump_json() for p in frozen.problems)
    db.save_set(frozen)
    assert db.get_set(frozen.set_id) == frozen
    run = db.create_run(frozen.set_id, db.get_model("mock-reference"))
    archive = tmp_path / "archive.jsonl"
    with archive.open("w", encoding="utf-8") as stream:
        for row in db.iter_export(run):
            stream.write(canonical(row) + "\n")
    restored = Store(tmp_path / "restored")
    result = restore_japanese_archive(restored, archive)
    assert result["inference_cases"] == 11500
    assert restored.get_set(frozen.set_id) == frozen
    # Restore must reject an extra inference case transactionally, even with a valid record.
    with archive.open("a", encoding="utf-8") as stream:
        stream.write(
            canonical({**frozen.problems[0].model_dump(), "type": "problem", "index": 11500}) + "\n"
        )
    rejected = Store(tmp_path / "rejected")
    with pytest.raises(ValueError):
        restore_japanese_archive(rejected, archive)
    with rejected.connection() as con:
        assert con.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert con.execute("SELECT count(*) FROM sets").fetchone()[0] == 0
    monkeypatch.setattr("llm_benchmark.api.ensure_repository_corpora", lambda store: None)
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "source"))
    response = CliRunner().invoke(
        app, ["generate", "--count", "10000", "--generators", ",".join(JAPANESE_ITEMS)]
    )
    assert response.exit_code == 0, response.output
    assert json.loads(response.stdout)["count"] == 11500
    with TestClient(create_app(tmp_path / "source"), base_url="http://127.0.0.1") as client:
        response = client.post("/api/sets", json=config.model_dump())
        assert response.status_code == 200, response.text
        assert response.json()["logical_count"] == 10000
        assert response.json()["count"] == 11500
    # The old API still records inference count in SetConfig and logical count separately.
    legacy_config = JapaneseConfig(corpus_key="artificial@test", count=10000, allow_unreviewed=True)
    legacy = build_japanese_set(db, legacy_config)
    assert legacy.config.count == 11500
    assert legacy.metadata["japanese"]["logical_count"] == 10000
    assert legacy.set_hash == build_japanese_set(db, legacy_config).set_hash


def test_combined_inference_and_ordinary_allocations_stay_bounded(tmp_path, monkeypatch):
    path = write_corpus(tmp_path / "pairs", [artificial("minimal_pair", i) for i in range(5751)])
    db = Store(tmp_path / "db")
    import_corpus(db, path)
    monkeypatch.setattr("llm_benchmark.combined.ensure_repository_corpora", lambda store: None)
    monkeypatch.setattr(
        "llm_benchmark.combined.repository_corpora", lambda: [{"key": "artificial@test"}]
    )
    with pytest.raises(ValueError, match="11500"):
        build_set(SetConfig(generator_ids=["japanese.minimal_pair"], count=5751), db)
    # A Japanese selection cannot bypass the ordinary-generator resource cap.
    db = Store(tmp_path / "small-db")
    import_corpus(db, write_corpus(tmp_path / "one-pair", [artificial("minimal_pair")]))
    with pytest.raises(ValueError, match="8000"):
        build_set(
            SetConfig(generator_ids=["math.expression", "japanese.minimal_pair"], count=10000), db
        )
