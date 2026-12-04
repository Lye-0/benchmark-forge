"""V3 contracts and grouping with synthetic fixtures, no private corpus text."""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_japanese import KINDS, artificial, execute, write_corpus

from llm_benchmark.domain import canonical
from llm_benchmark.japanese import build_japanese_set, corpus_problem, import_corpus
from llm_benchmark.japanese_grading import (
    HumanScore,
    Judgment,
    compare_judges,
    human_score,
    japanese_summary,
    validate_judgment,
)
from llm_benchmark.japanese_schema import CORE_AXES, RECORD, JapaneseConfig
from llm_benchmark.storage import Store


def v3(kind):
    r = artificial(kind)
    r.update(schema_version="1.2.0", tags=["naturalness"], knowledge_dependency="language_only")
    r["evaluation"]["rubric"] = f"ja_{kind}_v3"
    if kind in {"single_turn", "multi_turn"}:
        r["evaluation"]["axes"] = sorted(
            CORE_AXES | ({"context"} if kind == "multi_turn" else set())
        )
    return r


def corpus_v3(root):
    path = write_corpus(root, [v3(k) for k in KINDS], version="v3")
    manifest_path = path / "manifest.json"
    m = json.loads(manifest_path.read_text(encoding="utf-8"))
    m.update(schema_version="1.2.0", rubric_version="1.2.0")
    manifest_path.write_text(canonical(m), encoding="utf-8")
    return path


@pytest.mark.parametrize("kind", KINDS)
def test_v3_contract(kind):
    r = v3(kind)
    assert RECORD.validate_python(r).model_dump()["knowledge_dependency"] == "language_only"
    for field, value in [
        ("knowledge_dependency", None),
        ("tags", ["unknown"]),
        ("tags", ["naturalness"] * 2),
    ]:
        bad = {**r, field: value}
        with pytest.raises(ValidationError):
            RECORD.validate_python(bad)
    if kind in {"single_turn", "multi_turn"}:
        for axis in r["evaluation"]["axes"]:
            bad = copy.deepcopy(r)
            bad["evaluation"]["axes"].remove(axis)
            with pytest.raises(ValidationError):
                RECORD.validate_python(bad)
        p = corpus_problem(r, None, 42, "fixture@v3")
        scores = {a: 4 for a in r["evaluation"]["axes"]}
        scores["grammar"] = None
        with pytest.raises(ValueError):
            validate_judgment(p, Judgment(axis_scores=scores, reason="人工採点"))


@pytest.mark.asyncio
async def test_v3_freeze_groups_and_judge_comparison(tmp_path):
    path = corpus_v3(tmp_path / "corpus")
    db = Store(tmp_path / "db.sqlite")
    import_corpus(db, path)
    config = JapaneseConfig(corpus_key="artificial@v3", count=4, allow_unreviewed=True)
    frozen = build_japanese_set(db, config)
    assert frozen.grader_version == "japanese-v3"
    assert (
        build_japanese_set(db, JapaneseConfig.model_validate(config.model_dump())).set_hash
        == frozen.set_hash
    )
    db.save_set(frozen)
    run_id = await execute(db, frozen)
    report = japanese_summary(db, run_id)
    assert report["by_knowledge_dependency"]["language_only"]["single_turn"]["assigned"] == 1
    assert report["by_history_length"]["3"]["multi_turn"]["assigned"] == 1
    for index, p in enumerate(frozen.problems):
        if p.features["japanese"]["type"] not in {"single_turn", "multi_turn"}:
            continue
        for edition, score in [("a", 4), ("b", 2)]:
            human_score(
                db,
                run_id,
                index,
                HumanScore(
                    edition=edition,
                    evaluator="synthetic tester",
                    judgment=Judgment(
                        axis_scores={
                            axis: score for axis in p.features["japanese"]["evaluation"]["axes"]
                        },
                        reason="人工採点",
                    ),
                ),
            )
    comparison = compare_judges(db, run_id, "a", "b")
    assert comparison["comparable"] == 2
    assert comparison["axes"]["naturalness"] == {
        "n": 2,
        "mean_absolute_difference": 2.0,
        "exact_agreement": 0.0,
    }
    assert comparison["binary"]["n"] == 0
    from llm_benchmark.japanese_archive import restore_japanese_archive

    archive = tmp_path / "run.jsonl"
    archive.write_text(
        "".join(canonical(row) + "\n" for row in db.iter_export(run_id)), encoding="utf-8"
    )
    restored = Store(tmp_path / "restored.sqlite")
    restore_japanese_archive(restored, archive)
    assert restored.get_set(frozen.set_id).set_hash == frozen.set_hash
    assert compare_judges(restored, run_id, "a", "b") == comparison
    scored_index = next(
        i for i, p in enumerate(frozen.problems) if p.features["japanese"]["type"] == "single_turn"
    )
    with restored.connection() as con:
        con.execute(
            "UPDATE results SET data=json_set(data,'$.answer',?) WHERE run_id=? AND idx=?",
            ("ALTERED_SYNTHETIC_ANSWER", run_id, scored_index),
        )
    stale = compare_judges(restored, run_id, "a", "b")
    assert stale["comparable"] == 1
    assert stale["unverified_or_different_answers"] == 1
    with pytest.raises(ValueError):
        compare_judges(db, run_id, "a", "a")
    with pytest.raises(ValueError):
        compare_judges(db, run_id, "a", "missing")


@pytest.mark.parametrize("kind", KINDS)
def test_v3_published_schema_enforces_contract(kind):
    import jsonschema

    schema = json.loads(
        Path("docs/japanese/schemas/record.schema.json").read_text(encoding="utf-8")
    )
    record = v3(kind)
    jsonschema.validate(record, schema)
    del record["knowledge_dependency"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(record, schema)
    for old_version, revision in [("1.0.0", 1), ("1.1.0", 2)]:
        old = v3(kind)
        old["schema_version"] = old_version
        old["evaluation"]["rubric"] = f"ja_{kind}_v{revision}"
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(old, schema)
        with pytest.raises(ValidationError):
            RECORD.validate_python(old)
        old["knowledge_dependency"] = None
        jsonschema.validate(old, schema)
        RECORD.validate_python(old)
    record = v3(kind)
    if kind in {"single_turn", "multi_turn"}:
        record["evaluation"]["axes"].remove("grammar")
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(record, schema)


def test_v3_public_definitions_match_runtime():
    from llm_benchmark.japanese_rubrics import RUBRIC_V3
    from llm_benchmark.japanese_tags import TAG_ALIASES, TAG_REGISTRY, TAG_REGISTRY_VERSION

    for name in ["docs/japanese/rubric-1.2.0.json", "docs/japanese/rubrics/v3/common.json"]:
        assert json.loads(Path(name).read_text(encoding="utf-8")) == RUBRIC_V3
    registry = json.loads(Path("docs/japanese/tag-registry-1.0.0.json").read_text(encoding="utf-8"))
    assert registry == {
        "version": TAG_REGISTRY_VERSION,
        "tags": TAG_REGISTRY,
        "legacy_aliases": TAG_ALIASES,
    }
    assert all(tag["id"] == key for key, tag in TAG_REGISTRY.items())
    assert all(set(targets) <= TAG_REGISTRY.keys() for targets in TAG_ALIASES.values())
