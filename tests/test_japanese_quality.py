import json

import pytest
from test_japanese import KINDS, artificial, write_corpus
from typer.testing import CliRunner

from llm_benchmark.cli import app
from llm_benchmark.japanese import import_corpus
from llm_benchmark.japanese_quality import corpus_quality
from llm_benchmark.storage import Store


def test_quality_describes_formats_and_shortcut_signals_without_private_text(tmp_path):
    db = Store(tmp_path / "db")
    records = [artificial(kind) for kind in KINDS]
    selection = records[-1]
    selection["evaluation"]["correct_option_ids"] = ["a", "b"]
    selection["evaluation"]["option_scores"]["b"] = 1.0
    import_corpus(db, write_corpus(tmp_path / "corpus", records))
    report = corpus_quality(db, "artificial@test")
    assert report["count"] == 4
    assert report["distributions"]["types"] == dict.fromkeys(KINDS, 1)
    assert report["distributions"]["multi_turn_buckets"] == {"3": 1}
    assert report["response_selection"]["intentional_multiple_correct"] == 1
    baseline = report["response_selection"]["random_choice_baseline"]
    assert baseline["all"]["strict_accuracy"] == 0.5
    assert (
        baseline["all"]["partial_score"]
        == sum(selection["evaluation"]["option_scores"].values()) / 4
    )
    assert baseline["all"]["items"] == 1
    assert baseline[str(int(selection["target_difficulty"] // 20))] == baseline["all"]
    assert report["distributions"]["full_credit_ids"] == {"a": 1, "b": 1}
    assert report["distributions"]["full_credit_option_counts"] == {"2": 1}
    assert report["distributions"]["pair_history_structure"] == {"single_message": 1}
    for record in records:
        kind = record["type"]
        assert report["distributions"]["categories_by_type:" + kind] == {record["category_id"]: 1}
        assert set(report["distributions"]["tags_by_type:" + kind]) == set(record["tags"])
    assert report["distributions"]["option_scores"]["1.0"] == 2
    assert report["duplicates"]["normalized_exact_pairs"] == []
    assert "PRIVATE_" not in json.dumps(report)
    assert "人工テスト入力" not in json.dumps(report, ensure_ascii=False)
    assert report["distributions"]["validation_status"] == {"unreviewed": 4}
    with pytest.raises(ValueError):
        corpus_quality(db, "unknown@v1")


def test_quality_cli_never_overwrites_and_writes_utf8(tmp_path, monkeypatch):
    data = tmp_path / "data"
    db = Store(data)
    import_corpus(db, write_corpus(tmp_path / "corpus"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    output = tmp_path / "quality.json"
    runner = CliRunner()
    assert runner.invoke(app, ["corpus-quality", "artificial@test", str(output)]).exit_code == 0
    original = output.read_bytes()
    assert json.loads(original)["count"] == 4
    assert runner.invoke(app, ["corpus-quality", "artificial@test", str(output)]).exit_code == 1
    assert output.read_bytes() == original


def test_length_shortcuts_average_ties_and_items_separately(tmp_path):
    rows = [artificial("response_selection", i) for i in [0, 1]]
    for row in rows:
        for option, text in zip(row["input"]["options"], ["A", "B", "長い", "長文"], strict=True):
            option["content"] = text
    rows[0]["evaluation"]["correct_option_ids"] = ["a", "b"]
    rows[0]["evaluation"]["option_scores"] = {"a": 1, "b": 1, "c": 0.5, "d": 0}
    rows[0]["target_difficulty"] = 20
    rows[1]["evaluation"]["correct_option_ids"] = ["c"]
    rows[1]["evaluation"]["option_scores"] = {"a": 0, "b": 0, "c": 1, "d": 0}
    rows[1]["target_difficulty"] = 80
    db = Store(tmp_path / "db")
    import_corpus(db, write_corpus(tmp_path / "corpus", rows))
    selection = corpus_quality(db, "artificial@test")["response_selection"]
    lengths = selection["surface_length_heuristics"]
    assert lengths["longest"]["all"] == {
        "items": 2,
        "strict_accuracy": 0.25,
        "partial_score": 0.375,
    }
    assert lengths["shortest"]["all"]["strict_accuracy"] == 0.5
    assert lengths["longest"]["1"]["strict_accuracy"] == 0
    assert lengths["longest"]["4"]["strict_accuracy"] == 0.5
    assert selection["random_choice_baseline"]["all"]["strict_accuracy"] == 0.375
