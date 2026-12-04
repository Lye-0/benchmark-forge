"""Synthetic data only: these fixtures must never be adopted as the private corpus."""

import hashlib
import io
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from llm_benchmark.adapters import OllamaAdapter
from llm_benchmark.api import create_app
from llm_benchmark.cli import app
from llm_benchmark.domain import ModelConfig, Response, SetConfig, canonical
from llm_benchmark.japanese import build_japanese_set, corpora, import_corpus
from llm_benchmark.japanese_grading import (
    HumanScore,
    JudgeRequest,
    Judgment,
    human_score,
    japanese_summary,
    judge_run,
    rule_grade,
)
from llm_benchmark.japanese_schema import RECORD, JapaneseConfig
from llm_benchmark.runner import Scheduler, summarize
from llm_benchmark.storage import Store

KINDS = ["single_turn", "multi_turn", "minimal_pair", "response_selection"]


def artificial(kind: str, i: int = 0) -> dict:
    def user(text):
        return {"role": "user", "content": text}

    public = f"人工テスト入力 {kind} {i}。実際の評価問題ではありません。"
    evaluation = {
        "reference_answers": ["PRIVATE_REFERENCE"],
        "expected_features": ["PRIVATE_EXPECTATION"],
        "undesired_features": [],
        "rubric": f"ja_{kind}_v1",
        "axes": ["naturalness", "intent"],
    }
    inp = {"messages": [user(public)]}
    if kind == "multi_turn":
        inp = {
            "history_mode": "fixed",
            "context": "公開条件",
            "messages": [
                user(public),
                {"role": "assistant", "content": "固定された履歴"},
                user("更新した条件を使ってください。"),
            ],
        }
        evaluation["context_requirements"] = [
            {"fact": "PRIVATE_REQUIREMENT", "requirement": "discard"}
        ]
    if kind == "minimal_pair":
        inp = {
            "cases": [
                {
                    "case_id": case,
                    "messages": [user(public + case + "。選択ラベル: accept / decline")],
                }
                for case in ("a", "b")
            ]
        }
        evaluation = {
            "cases": [
                {
                    "case_id": case,
                    "expected_intent": "PRIVATE_INTENT",
                    "reference_answers": ["PRIVATE_REFERENCE"],
                    "accepted_labels": [label],
                }
                for case, label in [("a", "accept"), ("b", "decline")]
            ],
            "contrast": {
                "changed_feature": "public context",
                "unchanged_feature": "target",
                "expected_relation": "different_intent",
            },
            "rubric": "ja_minimal_pair_v1",
        }
    if kind == "response_selection":
        inp["options"] = [{"id": c, "content": "人工候補" + c} for c in "abcd"]
        evaluation = {
            "correct_option_ids": ["a"],
            "option_scores": {"a": 1.0, "b": 0.6, "c": 0.4, "d": 0.2},
            "option_explanations": {c: "PRIVATE_EXPLANATION" for c in "abcd"},
            "rubric": "ja_response_selection_v1",
        }
    return {
        "schema_version": "1.0.0",
        "problem_id": f"fixture-{kind}-{i}",
        "type": kind,
        "language": "ja",
        "category_id": "daily_conversation",
        "subcategory_id": "report",
        "tags": ["synthetic"],
        "target_difficulty": float(i % 100),
        "empirical_difficulty": None,
        "input": inp,
        "evaluation": evaluation,
        "provenance": {
            "source_type": "synthetic_fixture",
            "source_model": None,
            "batch_id": "test",
            "validation_status": "unreviewed",
            "creator": "test code",
            "usage_terms": "test-only artificial fixture",
        },
        "purpose": "evaluation_only",
    }


def write_corpus(root: Path, records=None, version="test") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    records = records if records is not None else [artificial(k) for k in KINDS]
    parts = []
    for kind in KINDS:
        rows = [r for r in records if r["type"] == kind]
        if not rows:
            continue
        raw = ("\n".join(canonical(r) for r in rows) + "\n").encode()
        (root / f"{kind}.jsonl").write_bytes(raw)
        parts.append(
            {
                "path": f"{kind}.jsonl",
                "type": kind,
                "count": len(rows),
                "bytes": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        )
    manifest = {
        "format": "forge-japanese-corpus-v1",
        "corpus_id": "artificial",
        "version": version,
        "purpose": "evaluation_only",
        "visibility": "private",
        "language": "ja",
        "schema_version": "1.0.0",
        "rubric_version": "1.0.0",
        "source": "synthetic tests; NOT natural corpus",
        "validation_status": "unreviewed",
        "files": parts,
    }
    (root / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    return root


@pytest.fixture()
def japanese(tmp_path):
    db = Store(tmp_path / "db")
    path = write_corpus(tmp_path / "corpus")
    import_corpus(db, path)
    config = JapaneseConfig(corpus_key="artificial@test", count=4, allow_unreviewed=True)
    frozen = build_japanese_set(db, config)
    db.save_set(frozen)
    return db, path, frozen


@pytest.mark.parametrize("kind", KINDS)
def test_schema_and_public_boundary(kind, japanese):
    db, _, frozen = japanese
    item = RECORD.validate_python(artificial(kind), strict=True)
    assert item.type == kind
    problems = [p for p in frozen.problems if p.grading_type == "japanese." + kind]
    assert len(problems) == (2 if kind == "minimal_pair" else 1)
    for p in problems:
        payload = p.public().model_dump_json()
        assert "PRIVATE_" not in payload
        assert "evaluation" not in payload and "provenance" not in payload
        assert p.public().messages[-1]["role"] == "user"
    if kind == "multi_turn":
        assert [m["role"] for m in problems[0].public().messages] == ["user", "assistant", "user"]
    if kind == "minimal_pair":
        assert (
            "decline" not in problems[0].public().prompt
            or "選択ラベル" in problems[0].public().prompt
        )
        assert problems[0].features["logical_id"] == problems[1].features["logical_id"]
        assert problems[0].problem_id != problems[1].problem_id


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(purpose="training"),
        lambda r: r.update(category_id="unknown"),
        lambda r: r.update(subcategory_id="unknown"),
        lambda r: r.update(target_difficulty=float("nan")),
        lambda r: r.update(target_difficulty=True),
        lambda r: r.update(extra="PRIVATE_SECRET"),
        lambda r: r["input"]["messages"][0].update(role="system"),
        lambda r: r["input"]["messages"][0].update(content="   "),
        lambda r: r["input"].update(secret="PRIVATE_SECRET"),
        lambda r: r["provenance"].update(validation_status="human_reviewed"),
        lambda r: r["evaluation"].update(axes=["madeup"]),
        lambda r: r["evaluation"].update(rubric="ja_multi_turn_v1"),
    ],
)
def test_reject_invalid_record(mutate):
    record = artificial("single_turn")
    mutate(record)
    with pytest.raises(ValidationError):
        RECORD.validate_python(record, strict=True)


@pytest.mark.parametrize("kind", ["minimal_pair", "response_selection"])
def test_reject_invalid_references(kind):
    r = artificial(kind)
    if kind == "minimal_pair":
        r["evaluation"]["cases"][1]["case_id"] = "a"
    else:
        r["evaluation"]["option_scores"]["a"] = 0.5
    with pytest.raises(ValidationError):
        RECORD.validate_python(r)


def test_import_idempotence_immutability_rollback_and_private_errors(japanese, tmp_path):
    db, path, _ = japanese
    first = corpora(db)
    import_corpus(db, path)
    assert corpora(db) == first
    new = write_corpus(tmp_path / "new", version="test")
    manifest = json.loads((new / "manifest.json").read_text(encoding="utf-8"))
    manifest["source"] = "different"
    (new / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="内容は非表示"):
        import_corpus(db, new)
    records = [artificial("single_turn", 1), artificial("single_turn", 1)]
    bad = write_corpus(tmp_path / "bad", records, version="bad")
    with pytest.raises(ValueError) as exc:
        import_corpus(db, bad)
    assert "PRIVATE_" not in str(exc.value)
    assert corpora(db) == first
    with db.connection() as con:
        assert con.execute("SELECT count(*) FROM japanese_items").fetchone()[0] == 4


@pytest.mark.parametrize(
    "attack",
    [
        "../outside.jsonl",
        "/etc/passwd",
        "https://example.com/a",
        "..\\outside",
        "./single_turn.jsonl",
    ],
)
def test_path_attacks(japanese, attack):
    db, path, _ = japanese
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    manifest["version"] = "bad"
    manifest["files"][0]["path"] = attack
    (path / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        import_corpus(db, path)


def test_symlink_and_hash_and_duplicate_json_keys(japanese, tmp_path):
    db, path, _ = japanese
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    original = path / manifest["files"][0]["path"]
    moved = tmp_path / "moved.jsonl"
    original.rename(moved)
    original.symlink_to(moved)
    with pytest.raises(ValueError):
        import_corpus(db, path)
    original.unlink()
    original.write_bytes(moved.read_bytes() + b" ")
    with pytest.raises(ValueError):
        import_corpus(db, path)
    (path / "manifest.json").write_text(
        '{"source":"PRIVATE_SECRET","source":"duplicate"}', encoding="utf-8"
    )
    with pytest.raises(ValueError) as exc:
        import_corpus(db, path)
    assert "PRIVATE_SECRET" not in str(exc.value)


def test_freeze_determinism_review_gate_and_upper_bounds(japanese):
    db, _, frozen = japanese
    config = JapaneseConfig(corpus_key="artificial@test", count=4, allow_unreviewed=True)
    other = build_japanese_set(db, config)
    assert other.set_hash == frozen.set_hash
    assert other.problems == frozen.problems
    assert len(other.problems) == 5
    with pytest.raises(ValueError):
        build_japanese_set(db, config.model_copy(update={"allow_unreviewed": False}))
    with pytest.raises(ValueError):
        build_japanese_set(db, config.model_copy(update={"count": 5}))
    with pytest.raises(ValueError):
        SetConfig(generator_ids=["x"], count=8001)
    assert (
        SetConfig(generator_ids=["japanese.corpus"], count=11500, evaluation_mode="japanese").count
        == 11500
    )


def test_rule_scores_do_not_match_references(japanese):
    _, _, frozen = japanese
    for p in frozen.problems:
        kind = p.features["japanese"]["type"]
        if kind in {"single_turn", "multi_turn"}:
            assert rule_grade(p, "PRIVATE_REFERENCE")["status"] == "pending"
        if kind == "response_selection":
            r = p.features["japanese"]
            mapping = r["display_mapping"]
            correct = next(display for display, internal in mapping.items() if internal == "a")
            assert rule_grade(p, "（" + correct + "）")["correct"]
            wrong = next(display for display, internal in mapping.items() if internal == "b")
            assert rule_grade(p, wrong)["score"] == 0.6
            assert not rule_grade(p, wrong)["correct"]
            assert rule_grade(p, correct + "。理由")["score"] == 0
        if kind == "minimal_pair":
            assert rule_grade(p, "accept")["correct"] == (p.features["case_id"] == "a")


async def execute(db, frozen):
    scheduler = Scheduler(db)
    run = db.create_run(frozen.set_id, db.get_model("mock-reference"))
    await scheduler.execute(run)
    return run


@pytest.mark.asyncio()
async def test_full_runner_pending_human_na_and_append_only(japanese):
    db, _, frozen = japanese
    run = await execute(db, frozen)
    report = summarize(db, run)
    assert report["accuracy"] is None
    assert report["completed"] == 5
    assert report["provisional"]
    assert report["japanese"]["scoring_states"] == {"pending": 2, "scored": 3}
    i = next(i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn")
    req = HumanScore(
        edition="human-v1",
        evaluator="fixture reviewer",
        judgment=Judgment(
            axis_scores={"naturalness": 4, "intent": None}, reason="artificial test judgment"
        ),
    )
    score = human_score(db, run, i, req)
    assert score["score"] == 1
    human_score(db, run, i, req)
    summary = japanese_summary(db, run, "human-v1")
    assert summary["by_type"]["single_turn"]["score"] == 1
    assert "intent" not in summary["axes"]
    assert summary["axes"]["naturalness"] == {"mean": 4, "n": 1}
    assert summary["by_type"]["single_turn"]["scored"] == 1
    with db.connection() as con:
        assert con.execute("SELECT count(*) FROM japanese_judgments").fetchone()[0] == 2
    with pytest.raises(ValueError):
        human_score(db, run, i, req.model_copy(update={"evaluator": "different"}))
    assert len(db.run(run)["results"]) == 5
    assert len([r for r in db.iter_export(run) if r["type"] == "japanese_judgment"]) == 2


@pytest.mark.asyncio()
async def test_judge_failures_retry_and_injection_boundary(japanese, monkeypatch):
    db, _, frozen = japanese
    run = await execute(db, frozen)
    db.save_model(
        ModelConfig(
            model_id="local-judge", name="Test judge", backend="ollama", model="independent"
        )
    )
    seen = []

    class Judge:
        async def complete(self, p):
            seen.append(p.prompt)
            return Response(
                text='{"axis_scores":{"naturalness":4,"intent":4},"correct":null,"reason":"test","flags":[]}'
            )

    monkeypatch.setattr("llm_benchmark.japanese_grading.make_adapter", lambda c: Judge())
    request = JudgeRequest(edition="judge-v1", judge_model_id="local-judge")
    result = await judge_run(db, run, request)
    assert result["scored"] == 2
    assert result["failed"] == 0
    assert "信頼できない" in seen[0] and "PRIVATE_REFERENCE" in seen[0]
    assert (await judge_run(db, run, request))["scored"] == 0
    assert len(seen) == 2

    class BadJudge:
        async def complete(self, p):
            return Response(text='{"axis_scores":{"naturalness":99},"reason":"PRIVATE_SECRET"}')

    monkeypatch.setattr("llm_benchmark.japanese_grading.make_adapter", lambda c: BadJudge())
    bad = await judge_run(db, run, request.model_copy(update={"edition": "bad-v1"}))
    assert bad["failed"] == 2
    summary = japanese_summary(db, run, "bad-v1")
    assert summary["scoring_states"]["failed"] == 2
    assert summary["by_type"]["single_turn"]["score"] is None
    db.save_model(ModelConfig(model_id="same", name="same", backend="ollama", model="reference"))
    # Same backend/model/endpoint as target is rejected even with different registration IDs.
    with db.connection() as con:
        target = db.get_model("same").model_dump()
        con.execute("UPDATE runs SET model=? WHERE id=?", (canonical(target), run))
    with pytest.raises(ValueError, match="自己採点"):
        await judge_run(db, run, JudgeRequest(edition="self", judge_model_id="same"))


@pytest.mark.asyncio()
async def test_ollama_messages_contain_only_public_input(japanese):
    _, _, frozen = japanese
    p = next(p for p in frozen.problems if p.grading_type == "japanese.multi_turn")
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": "test"}, "done": True})

    adapter = OllamaAdapter(
        ModelConfig(model_id="local", name="local", backend="ollama"), httpx.MockTransport(handler)
    )
    await adapter.complete(p.public())
    assert len(requests[0]["messages"]) == 3
    assert "公開条件" in requests[0]["messages"][0]["content"]
    assert "PRIVATE_" not in canonical(requests[0])


def test_ui_api_import_restricts_paths_and_cli(tmp_path, monkeypatch):
    data = tmp_path / "data"
    app_api = create_app(data)
    write_corpus(data / "corpus-inbox" / "fixture")
    with TestClient(app_api, base_url="http://127.0.0.1") as client:
        assert client.get("/api/japanese/inbox").json()["directories"] == ["fixture"]
        assert (
            client.post("/api/japanese/import", json={"directory": "../fixture"}).status_code == 422
        )
        assert client.post("/api/japanese/import", json={"directory": "fixture"}).status_code == 200
        result = client.post(
            "/api/japanese/sets",
            json={"corpus_key": "artificial@test", "count": 4, "allow_unreviewed": True},
        )
        assert result.status_code == 200
        assert result.json()["logical_count"] == 4 and result.json()["inference_count"] == 5
        assert "PRIVATE_" not in canonical(result.json()["sample"])
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    runner = CliRunner()
    assert runner.invoke(app, ["corpus-list"]).exit_code == 0
    config = tmp_path / "config.json"
    config.write_text(
        '{"corpus_key":"artificial@test","count":4,"allow_unreviewed":true}', encoding="utf-8"
    )
    assert runner.invoke(app, ["japanese-set", str(config)]).exit_code == 0


@pytest.mark.asyncio()
@pytest.mark.parametrize("default_encoding", ["utf-8", "cp1252", "cp932"])
async def test_private_archive_restore_preserves_set_results_and_judgments(
    japanese, tmp_path, monkeypatch, default_encoding
):
    from llm_benchmark.japanese_archive import restore_japanese_archive

    # Exercise Windows legacy defaults on Linux too. Explicit UTF-8 must win
    # for both roundtrip verification and the later tampered-archive write.
    def text_encoding(encoding, stacklevel=2):
        return default_encoding if encoding is None else encoding

    monkeypatch.setattr(io, "text_encoding", text_encoding)
    db, _, frozen = japanese
    run = await execute(db, frozen)
    index = next(
        i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn"
    )
    human_score(
        db,
        run,
        index,
        HumanScore(
            edition="human-v1",
            evaluator="fixture",
            judgment=Judgment(axis_scores={"naturalness": 3, "intent": 4}, reason="synthetic"),
        ),
    )
    path = tmp_path / "private-archive.jsonl"
    path.write_text("".join(canonical(row) + "\n" for row in db.iter_export(run)), encoding="utf-8")
    restored = Store(tmp_path / "restored")
    result = restore_japanese_archive(restored, path)
    assert result["inference_cases"] == 5
    assert restored.get_set(frozen.set_id) == frozen
    assert restored.run(run)["results"] == db.run(run)["results"]
    assert japanese_summary(restored, run, "human-v1") == japanese_summary(db, run, "human-v1")
    with pytest.raises(ValueError):
        restore_japanese_archive(restored, path)
    bad = path.read_text(encoding="utf-8").replace("PRIVATE_REFERENCE", "tampered")
    path.write_text(bad, encoding="utf-8")
    failed = Store(tmp_path / "rollback")
    with pytest.raises(ValueError):
        restore_japanese_archive(failed, path)
    assert failed.run_ids() == []
    with failed.connection() as con:
        assert con.execute("SELECT count(*) FROM sets").fetchone()[0] == 0


@pytest.mark.asyncio()
async def test_retry_failed_pair_case_preserves_success(japanese, monkeypatch):
    db, _, frozen = japanese
    seen = []
    fail = True

    class Adapter:
        async def complete(self, p):
            seen.append(p.problem_id)
            problem = next(item for item in frozen.problems if item.problem_id == p.problem_id)
            if problem.features["case_id"] == "b" and fail:
                raise TimeoutError
            return Response(text="accept")

    monkeypatch.setattr("llm_benchmark.runner.make_adapter", lambda c: Adapter())
    run = await execute(db, frozen)
    before = db.run(run)["results"]
    successful = next(r for r in before if frozen.problems[r.index].features["case_id"] == "a")
    fail = False
    db.retry_failed(run)
    await Scheduler(db).execute(run)
    after = db.run(run)["results"]
    assert successful == next(r for r in after if r.index == successful.index)
    assert seen.count(successful.problem_id) == 1
    b = next(p for p in frozen.problems if p.features["case_id"] == "b")
    assert seen.count(b.problem_id) == 2
    pair = japanese_summary(db, run)["by_type"]["minimal_pair"]
    assert pair["strict_accuracy"] == 0
    assert pair["partial_score"] == 0.5


def test_judgment_rejects_boolean_nonfinite_and_all_na(japanese):
    from llm_benchmark.japanese_grading import validate_judgment

    _, _, frozen = japanese
    problem = next(p for p in frozen.problems if p.grading_type == "japanese.single_turn")
    with pytest.raises(ValidationError):
        Judgment(axis_scores={"naturalness": True}, reason="test")
    with pytest.raises(ValueError):
        validate_judgment(
            problem, Judgment(axis_scores={"naturalness": None, "intent": None}, reason="test")
        )
    with pytest.raises(ValueError):
        validate_judgment(problem, Judgment(axis_scores={"naturalness": 4}, reason="test"))


def test_transformers_chat_template_required_and_role_preserved(japanese, tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from llm_benchmark.transformers_worker import infer

    _, _, frozen = japanese
    problem = next(p for p in frozen.problems if p.grading_type == "japanese.multi_turn").public()
    torch, transformers = MagicMock(), MagicMock()
    torch.__version__ = "fixture"
    transformers.__version__ = "fixture"
    torch.version.cuda = None
    tokenizer = transformers.AutoTokenizer.from_pretrained.return_value
    tokenizer.chat_template = "local"
    tokenizer.apply_chat_template.return_value = "PUBLIC_CHAT"
    tensor = MagicMock()
    tensor.shape = (1, 3)
    tokenizer.return_value = {"input_ids": tensor}
    tokenizer.decode.return_value = "answer"
    model = transformers.AutoModelForCausalLM.from_pretrained.return_value.to.return_value
    model.config.max_position_embeddings = 100
    model.generate.return_value.__getitem__.return_value = [7]
    monkeypatch.setattr(
        "importlib.import_module", lambda name: {"torch": torch, "transformers": transformers}[name]
    )
    infer(
        ModelConfig(
            model_id="local",
            name="local",
            backend="transformers",
            model=str(tmp_path),
            max_tokens=10,
        ),
        problem,
    )
    sent = tokenizer.apply_chat_template.call_args.args[0]
    assert len(sent) == 3 and sent[1]["role"] == "assistant"
    assert "PRIVATE_" not in canonical(sent)
    tokenizer.chat_template = None
    with pytest.raises(ValueError, match="chat template"):
        infer(
            ModelConfig(
                model_id="local", name="local", backend="transformers", model=str(tmp_path)
            ),
            problem,
        )
