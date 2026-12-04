"""Version coexistence using artificial fixtures only, never production corpus text."""

import io
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_japanese import KINDS, artificial, execute, write_corpus

from llm_benchmark.domain import ModelConfig, Response, canonical, digest
from llm_benchmark.japanese import build_japanese_set, corpus_problem, import_corpus
from llm_benchmark.japanese_archive import restore_japanese_archive
from llm_benchmark.japanese_grading import (
    JUDGE_INSTRUCTION,
    JUDGE_INSTRUCTION_V2,
    HumanScore,
    JudgeRequest,
    Judgment,
    human_score,
    japanese_summary,
    judge_run,
    rule_grade,
    validate_judgment,
)
from llm_benchmark.japanese_rubrics import RUBRIC, RUBRIC_V2
from llm_benchmark.japanese_schema import AXES, RECORD, JapaneseConfig, Manifest
from llm_benchmark.storage import Store


def v2(kind):
    record = artificial(kind)
    record["schema_version"] = "1.1.0"
    record["evaluation"]["rubric"] = f"ja_{kind}_v2"
    return record


def corpus_v2(root):
    path = write_corpus(root, [v2(k) for k in KINDS], version="v2")
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest.update(schema_version="1.1.0", rubric_version="1.1.0")
    (path / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    return path


@pytest.mark.parametrize("kind", KINDS)
def test_version_contract(kind):
    record = v2(kind)
    assert RECORD.validate_python(record, strict=True).schema_version == "1.1.0"
    record["evaluation"]["rubric"] = f"ja_{kind}_v1"
    with pytest.raises(ValidationError):
        RECORD.validate_python(record)
    record["schema_version"] = "1.0.0"
    assert RECORD.validate_python(record).schema_version == "1.0.0"
    record["evaluation"]["rubric"] = f"ja_{kind}_v2"
    with pytest.raises(ValidationError):
        RECORD.validate_python(record)


@pytest.mark.parametrize("kind", ["single_turn", "multi_turn"])
def test_explicit_axes_and_no_na(kind):
    record = v2(kind)
    problem = corpus_problem(RECORD.validate_python(record).model_dump(), None, 42, "test@v2")
    for axes in (
        {"naturalness": 4},
        {"naturalness": 4, "intent": None},
        {"naturalness": 4, "intent": 3, "grammar": 4},
    ):
        with pytest.raises(ValueError):
            validate_judgment(problem, Judgment(axis_scores=axes, reason="synthetic"))
    score = validate_judgment(
        problem, Judgment(axis_scores={"naturalness": 4, "intent": 2}, reason="synthetic")
    )
    assert score["score"] == 0.75
    assert score["rubric_version"] == "1.1.0"
    del record["evaluation"]["axes"]
    with pytest.raises(ValidationError):
        RECORD.validate_python(record)
    record["schema_version"] = "1.0.0"
    record["evaluation"]["rubric"] = f"ja_{kind}_v1"
    assert RECORD.validate_python(record).evaluation.axes == list(AXES)


def test_legacy_hashes_and_anchors():
    assert digest(RUBRIC) == "e5f10300c4a57093c700c488f90522fe8113f6d9fc39038658de5b64ab78927d"
    assert (
        digest({"instruction": JUDGE_INSTRUCTION, "rubric": RUBRIC})
        == "dc97528792fff56c2db765b029cd52428e9ca6a2e5dbec0943d10ab6f8851a17"
    )
    assert (
        digest(RECORD.validate_python(artificial("single_turn")).model_dump())
        == "c7976c055070aff0d8401f51745a2c31082b63784b12b2c401f715002fe3b90c"
    )
    assert set(RUBRIC_V2["anchors"]) == set(AXES)
    for anchors in RUBRIC_V2["anchors"].values():
        assert set(anchors) == set("01234") and len(set(anchors.values())) == 5
        assert "僅少" in anchors["3"]
    assert RUBRIC == json.loads(
        Path("docs/japanese/rubrics/common.json").read_text(encoding="utf-8")
    )


def test_manifest_consistency_and_reimport(tmp_path):
    path = corpus_v2(tmp_path / "corpus")
    db = Store(tmp_path / "db")
    first = import_corpus(db, path)
    assert import_corpus(db, path) == first
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest["rubric_version"] = "1.0.0"
    with pytest.raises(ValidationError):
        Manifest.model_validate(manifest)
    manifest["schema_version"] = "1.0.0"
    manifest["version"] = "mixed"
    (path / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="内容は非表示"):
        import_corpus(db, path)


def test_selection_multiple_full_credit_and_partial():
    record = v2("response_selection")
    record["evaluation"]["correct_option_ids"] = ["a", "d"]
    record["evaluation"]["option_scores"]["d"] = 1.0
    record = RECORD.validate_python(record).model_dump()
    record["display_mapping"] = {str(i + 1): c for i, c in enumerate("abcd")}
    problem = corpus_problem(record, None, 42, "test@v2")
    for answer, score, correct in [
        ("1", 1, True),
        ("2", 0.6, False),
        ("3", 0.4, False),
        ("4", 1, True),
    ]:
        value = rule_grade(problem, answer)
        assert (value["score"], value["correct"], value["rubric_version"]) == (
            score,
            correct,
            "1.1.0",
        )


@pytest.mark.parametrize("default_encoding", ["utf-8", "cp1252", "cp932"])
async def test_v2_judge_human_summary_restore_and_legacy_history(
    tmp_path, monkeypatch, default_encoding
):
    # Emulate legacy Windows defaults; explicit UTF-8 must win for every text boundary.
    def text_encoding(encoding, stacklevel=2):
        return default_encoding if encoding is None else encoding

    monkeypatch.setattr(io, "text_encoding", text_encoding)
    db = Store(tmp_path / "db")
    import_corpus(db, write_corpus(tmp_path / "legacy"))
    old = build_japanese_set(
        db, JapaneseConfig(corpus_key="artificial@test", count=4, allow_unreviewed=True)
    )
    # Captured from the unchanged HEAD implementation before v2 support.
    assert old.set_hash == "b446208c4360108ee8d1c5040abf55f05184321cc2ec218629bdfd378954d678"
    db.save_set(old)
    old_run = await execute(db, old)
    old_export = list(db.iter_export(old_run))
    import_corpus(db, corpus_v2(tmp_path / "v2"))
    frozen = build_japanese_set(
        db, JapaneseConfig(corpus_key="artificial@v2", count=4, allow_unreviewed=True)
    )
    db.save_set(frozen)
    assert frozen.grader_version == "japanese-v2"
    assert frozen.metadata["japanese"]["rubric_version"] == "1.1.0"
    for problem in frozen.problems:
        assert "PRIVATE_" not in canonical(problem.public().model_dump())
    run = await execute(db, frozen)
    index = next(
        i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn"
    )
    request = HumanScore(
        edition="human",
        evaluator="synthetic",
        judgment=Judgment(axis_scores={"naturalness": 4, "intent": 2}, reason="synthetic"),
    )
    value = human_score(db, run, index, request)
    assert value["configuration"]["rubric_version"] == "1.1.0"
    # Same edition cannot silently change version, even if evaluator identity is unchanged.
    with db.connection() as con:
        bad = dict(value)
        bad["configuration"] = {**value["configuration"], "rubric_version": "1.0.0"}
        con.execute("UPDATE japanese_judgments SET data=? WHERE run_id=?", (canonical(bad), run))
    with pytest.raises(ValueError, match="条件"):
        human_score(db, run, index, request)
    with db.connection() as con:
        con.execute("UPDATE japanese_judgments SET data=? WHERE run_id=?", (canonical(value), run))
    db.save_model(
        ModelConfig(model_id="judge", name="synthetic", backend="ollama", model="independent")
    )
    prompts = []

    class Judge:
        async def complete(self, problem):
            prompts.append(problem.prompt)
            return Response(
                text=canonical(
                    {"axis_scores": {"naturalness": 4, "intent": None}, "reason": "synthetic"}
                )
            )

    monkeypatch.setattr("llm_benchmark.japanese_grading.make_adapter", lambda _: Judge())
    result = await judge_run(db, run, JudgeRequest(edition="judge", judge_model_id="judge"))
    assert result["failed"] == 2 and result["scored"] == 0
    assert all(p.startswith(JUDGE_INSTRUCTION_V2) for p in prompts)
    assert japanese_summary(db, run, "judge")["provisional"]
    with db.connection() as con:
        cfg = json.loads(
            con.execute(
                "SELECT data FROM japanese_judgments WHERE edition='judge' LIMIT 1"
            ).fetchone()[0]
        )["configuration"]
    assert cfg["rubric_version"] == "1.1.0"
    assert cfg["prompt_hash"] == digest({"instruction": JUDGE_INSTRUCTION_V2, "rubric": RUBRIC_V2})
    archive = tmp_path / "archive.jsonl"
    archive.write_text("".join(canonical(r) + "\n" for r in db.iter_export(run)), encoding="utf-8")
    restored = Store(tmp_path / "restored")
    restore_japanese_archive(restored, archive)
    assert restored.get_set(frozen.set_id) == frozen
    assert japanese_summary(restored, run, "human") == japanese_summary(db, run, "human")
    assert list(db.iter_export(old_run)) == old_export
    assert (
        build_japanese_set(
            db, JapaneseConfig(corpus_key="artificial@test", count=4, allow_unreviewed=True)
        ).set_hash
        == old.set_hash
    )


def test_published_schemas_match_runtime():
    from llm_benchmark.japanese_schema import (
        Common,
        MinimalPair,
        MultiTurn,
        ResponseSelection,
        SingleTurn,
    )

    models = {
        "common": Common,
        "manifest": Manifest,
        "single_turn": SingleTurn,
        "multi_turn": MultiTurn,
        "minimal_pair": MinimalPair,
        "response_selection": ResponseSelection,
    }
    for name, model in models.items():
        assert (
            json.loads(
                Path(f"docs/japanese/schemas/{name}.schema.json").read_text(encoding="utf-8")
            )
            == model.model_json_schema()
        )
    assert (
        json.loads(Path("docs/japanese/schemas/record.schema.json").read_text(encoding="utf-8"))
        == RECORD.json_schema()
    )
    schema = SingleTurn.model_json_schema()
    assert schema["allOf"][1]["then"]["properties"]["evaluation"]["required"] == ["axes"]
    assert (
        schema["allOf"][1]["then"]["properties"]["evaluation"]["properties"]["rubric"]["const"]
        == "ja_single_turn_v2"
    )
    assert schema["$defs"]["FreeEvaluation"]["properties"]["axes"]["uniqueItems"] is True


def test_v2_freeze_normalizes_defaults_and_saved_config(tmp_path):
    db = Store(tmp_path / "db")
    import_corpus(db, corpus_v2(tmp_path / "v2"))
    implicit = JapaneseConfig(corpus_key="artificial@v2", count=4, allow_unreviewed=True)
    explicit = JapaneseConfig(
        corpus_key="artificial@v2",
        count=4,
        allow_unreviewed=True,
        difficulty_min=0,
        difficulty_max=100,
    )
    first = build_japanese_set(db, implicit)
    second = build_japanese_set(db, explicit)
    assert first.set_hash == second.set_hash
    assert first.metadata == second.metadata
    db.save_set(first)
    saved = db.get_set(first.set_id)
    restored_config = JapaneseConfig.model_validate(saved.metadata["japanese"]["config"])
    rebuilt = build_japanese_set(db, restored_config)
    assert rebuilt.set_hash == first.set_hash
    assert rebuilt.metadata == first.metadata
    assert rebuilt.problems == first.problems
