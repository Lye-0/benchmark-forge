"""Shared selection must execute Japanese and deterministic problems together."""

import pytest
from fastapi.testclient import TestClient
from test_japanese import execute

from llm_benchmark.api import create_app
from llm_benchmark.combined import JAPANESE_ITEMS
from llm_benchmark.domain import SetConfig
from llm_benchmark.japanese_grading import HumanScore, Judgment, human_score, japanese_summary
from llm_benchmark.japanese_repository import dataset_root
from llm_benchmark.japanese_schema import Manifest
from llm_benchmark.runner import summarize
from llm_benchmark.sets import build_set
from llm_benchmark.storage import Store


def config(**kwargs):
    return SetConfig(
        generator_ids=["math.expression", *JAPANESE_ITEMS], count=10, seed=42, **kwargs
    )


@pytest.mark.asyncio()
async def test_shared_set_runner_scoring_and_reproducibility(tmp_path):
    db = Store(tmp_path)
    frozen = build_set(config(), db)
    assert frozen.set_hash == build_set(config(), db).set_hash
    assert {p.category_id for p in frozen.problems} == {"01", "17"}
    assert frozen.metadata["combined"]["logical_count"] == 10
    assert len(frozen.problems) > 10  # MP pair is one logical question.
    db.save_set(frozen)
    run = await execute(db, frozen)
    report = summarize(db, run)
    assert report["status"] == "completed"
    assert report["accuracy"] == 1
    assert report["micro_accuracy"] == 1
    assert report["japanese"]["inference_count"] < report["total"]
    assert report["japanese"]["scoring_states"]["pending"] >= 2
    index = next(
        i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn"
    )
    record = frozen.problems[index].features["japanese"]
    human_score(
        db,
        run,
        index,
        HumanScore(
            edition="fixture",
            evaluator="Synthetic test",
            judgment=Judgment(
                axis_scores={a: 4 for a in record["evaluation"]["axes"]},
                reason="Synthetic software check only",
            ),
        ),
    )
    assert japanese_summary(db, run, "fixture")["by_type"]["single_turn"]["observed_quality"] == 1
    # References and scoring conditions never cross the inference boundary.
    public = frozen.problems[index].public().model_dump()
    assert "evaluation" not in public and "reference_answers" not in str(public)
    assert summarize(db, run)["accuracy"] == 1


def test_shared_api_registry_and_freeze(tmp_path):
    with TestClient(create_app(tmp_path), base_url="http://127.0.0.1") as client:
        registry = client.get("/api/registry").json()
        category = next(c for c in registry["categories"] if c["name"] == "日本語能力")
        assert len(category["subcategories"][0]["generators"]) == 4
        result = client.post("/api/sets", json=config().model_dump())
        assert result.status_code == 200, result.text
        assert result.json()["logical_count"] == 10
        assert result.json()["count"] > 10


@pytest.mark.parametrize("fixed_ratio", [0, 1])
def test_fixed_corpus_is_selected_for_every_ratio(tmp_path, fixed_ratio):
    db = Store(tmp_path)
    frozen = build_set(
        SetConfig(generator_ids=["japanese.single_turn"], count=3, fixed_ratio=fixed_ratio), db
    )
    assert all(p.origin == "fixed" for p in frozen.problems)
    assert len(frozen.problems) == 3


def test_fixed_data_capacity_and_unknown_selection_fail_without_substitution(tmp_path):
    db = Store(tmp_path)
    manifest = Manifest.model_validate_json((dataset_root() / "manifest.json").read_bytes())
    available = sum(part.count for part in manifest.files if part.type == "single_turn")
    with pytest.raises(ValueError):
        build_set(SetConfig(generator_ids=["japanese.single_turn"], count=available + 1), db)
    with pytest.raises(ValueError):
        build_set(SetConfig(generator_ids=["japanese.unknown"], count=4), db)


@pytest.mark.asyncio()
async def test_combined_archive_restores_results_and_scores(tmp_path):
    from llm_benchmark.domain import canonical
    from llm_benchmark.japanese_archive import restore_japanese_archive

    db = Store(tmp_path / "source")
    frozen = build_set(config(), db)
    db.save_set(frozen)
    run = await execute(db, frozen)
    index = next(
        i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn"
    )
    record = frozen.problems[index].features["japanese"]
    human_score(
        db,
        run,
        index,
        HumanScore(
            edition="fixture",
            evaluator="Synthetic test",
            judgment=Judgment(
                axis_scores={a: 3 for a in record["evaluation"]["axes"]},
                reason="Synthetic software check only",
            ),
        ),
    )
    archive = tmp_path / "local-archive.jsonl"
    archive.write_text(
        "".join(canonical(row) + "\n" for row in db.iter_export(run)), encoding="utf-8"
    )
    restored = Store(tmp_path / "restored")
    restore_japanese_archive(restored, archive)
    assert restored.get_set(frozen.set_id) == frozen
    assert restored.run(run)["results"] == db.run(run)["results"]
    assert japanese_summary(restored, run, "fixture") == japanese_summary(db, run, "fixture")


def test_shared_cli_includes_fixed_selection(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from llm_benchmark.cli import app

    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path))
    runner = CliRunner()
    registry = json.loads(runner.invoke(app, ["generators"]).stdout)
    assert any(c["name"] == "日本語能力" for c in registry)
    response = runner.invoke(
        app, ["generate", "--count", "8", "--generators", "math.expression,japanese.single_turn"]
    )
    assert response.exit_code == 0, response.stdout
    db = Store(tmp_path)
    with db.connection() as con:
        data = json.loads(con.execute("SELECT data FROM sets").fetchone()[0])
    assert data["metadata"]["combined"]["logical_count"] == 8


def test_combined_quality_is_not_exported_as_binary_calibration():
    from llm_benchmark.analysis import calibration_rows

    with pytest.raises(ValueError):
        calibration_rows(
            {
                "test_only": False,
                "provisional": False,
                "profile_version": "Combined Preview v1",
                "measurement_kind": "text",
                "set_metadata": {"japanese": {}},
            }
        )
