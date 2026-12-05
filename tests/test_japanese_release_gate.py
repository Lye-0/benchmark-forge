"""Release evidence/inventory failures must not pass a structure gate."""

import json
import runpy
from pathlib import Path

import pytest
from test_japanese import KINDS, write_corpus
from test_japanese_v3 import v3

from llm_benchmark.domain import digest

VALIDATE = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/validate_japanese_release.py")
)["validate"]


def fixture_release(root):
    records = [v3(k) for k in KINDS]
    for record in records:
        record["provenance"]["validation_status"] = "ai_reviewed"
        record["provenance"]["review_notes"] = (
            "Synthetic test state only; not a real corpus review."
        )
    records[-1]["evaluation"]["option_scores"] = {"a": 1.0, "b": 0.5, "c": 0.25, "d": 0.0}
    path = write_corpus(root, records, version="v3")
    mpath = path / "manifest.json"
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    manifest.update(schema_version="1.2.0", rubric_version="1.2.0")
    mpath.write_text(json.dumps(manifest), encoding="utf-8")
    index = path / "review.json"
    index.write_text(
        json.dumps(
            {
                "records": [
                    {"id": r["problem_id"], "final_hash": digest(r), "judgment": "accept"}
                    for r in records
                ]
            }
        ),
        encoding="utf-8",
    )
    return path, index


def test_gate_validates_real_case_count_and_current_review_hashes(tmp_path):
    root, index = fixture_release(tmp_path)
    result = VALIDATE(root, 4, index)
    assert result["count"] == 4
    assert result["inference_cases"] == 5
    assert result["recorded_accepted_review_hashes_verified"] == 4
    with pytest.raises(ValueError, match="Gate count"):
        VALIDATE(root, 10000, index)
    evidence = json.loads(index.read_text(encoding="utf-8"))
    evidence["records"][0]["final_hash"] = "0" * 64
    index.write_text(json.dumps(evidence), encoding="utf-8")
    with pytest.raises(ValueError, match="review evidence"):
        VALIDATE(root, 4, index)


def test_gate_rejects_unlisted_copies_and_physical_tampering(tmp_path):
    root, index = fixture_release(tmp_path)
    source = root / "single_turn.jsonl"
    copy = root / "duplicate.jsonl"
    copy.write_bytes(source.read_bytes())
    with pytest.raises(ValueError, match="Unlisted"):
        VALIDATE(root, 4, index)
    copy.unlink()
    source.write_bytes(source.read_bytes() + b" ")
    with pytest.raises(ValueError, match="Part integrity"):
        VALIDATE(root, 4, index)


@pytest.mark.parametrize(
    "review_kind",
    [
        "new_individually_authored_independent_ai_review",
        "existing_id_individually_reauthored_independent_ai_review",
    ],
)
def test_gate_verifies_semantics_unchanged_since_independent_reading(tmp_path, review_kind):
    import copy

    root, index = fixture_release(tmp_path)
    row = json.loads((root / "single_turn.jsonl").read_text(encoding="utf-8").splitlines()[0])
    draft = copy.deepcopy(row)
    draft["provenance"].update(validation_status="unreviewed", review_notes="Synthetic draft only")
    reviewed_hash = digest(draft)
    pid = row["problem_id"]
    provenance_hash = digest(draft["provenance"])
    evidence = json.loads(index.read_text(encoding="utf-8"))
    entry = next(e for e in evidence["records"] if e["id"] == pid)
    entry.update(
        kind=review_kind,
        reviewed_hash=reviewed_hash,
        reviewer="fixture-peer",
        evidence="review.json",
    )
    evidence["metadata_transitions"] = ["transition.json"]
    index.write_text(json.dumps(evidence), encoding="utf-8")
    quality = root / "quality"
    quality.mkdir()
    decision = {
        "reviewer": "fixture-peer",
        "final_records": [
            {
                "id": pid,
                "reviewed_hash": reviewed_hash,
                "judgment": "accept",
                "basis": "Synthetic chain test",
            }
        ],
    }
    transition = {
        "draft_provenance_versions": {provenance_hash: draft["provenance"]},
        "records": [
            {
                "id": pid,
                "reviewed_hash": reviewed_hash,
                "final_hash": digest(row),
                "draft_provenance_hash": provenance_hash,
            }
        ],
    }
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    path = quality / "transition.json"
    path.write_text(json.dumps(transition), encoding="utf-8")
    assert VALIDATE(root, 4, index)["draft_to_release_independent_review_chains_verified"] == 1
    original = copy.deepcopy(draft)
    original["problem_id"] = "original-draft-id"
    original["provenance"]["batch_id"] = "original-batch"
    decision["final_records"][0].update(
        source_id=original["problem_id"],
        source_batch_id="original-batch",
        source_reviewed_hash=digest(original),
    )
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    assert VALIDATE(root, 4, index)["draft_to_release_independent_review_chains_verified"] == 1
    decision["final_records"][0]["source_reviewed_hash"] = "0" * 64
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    with pytest.raises(ValueError, match="ID assignment mismatch"):
        VALIDATE(root, 4, index)
    decision["final_records"][0]["source_reviewed_hash"] = digest(original)
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    transition["records"][0]["final_hash"] = "0" * 64
    path.write_text(json.dumps(transition), encoding="utf-8")
    with pytest.raises(ValueError, match="semantic/review hash"):
        VALIDATE(root, 4, index)
    transition["records"][0]["final_hash"] = digest(row)
    path.write_text(json.dumps(transition), encoding="utf-8")
    # A later independent reader can own this case while the batch retains its first reviewer.
    decision["reviewer"] = row["provenance"]["creator"]
    decision["final_records"][0]["reviewer"] = "fixture-peer"
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    assert VALIDATE(root, 4, index)["draft_to_release_independent_review_chains_verified"] == 1
    decision["final_records"][0]["reviewer"] = decision["reviewer"]
    entry["reviewer"] = decision["reviewer"]
    index.write_text(json.dumps(evidence), encoding="utf-8")
    (quality / "review.json").write_text(json.dumps(decision), encoding="utf-8")
    with pytest.raises(ValueError, match="identity mismatch"):
        VALIDATE(root, 4, index)


def test_gate_rejects_unperformed_partial_score_calibration_claim(tmp_path):
    import hashlib

    root, _ = fixture_release(tmp_path)
    part = root / "response_selection.jsonl"
    row = json.loads(part.read_text(encoding="utf-8").splitlines()[0])
    row["evaluation"]["partial_scores_calibrated"] = True
    part.write_text(json.dumps(row) + "\n", encoding="utf-8")
    manifest_path = root / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inventory = next(p for p in manifest["files"] if p["type"] == "response_selection")
    inventory.update(
        bytes=part.stat().st_size, sha256=hashlib.sha256(part.read_bytes()).hexdigest()
    )
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="calibration has not been performed"):
        VALIDATE(root, 4)


def test_authoring_summary_uses_reviewed_replacement_instead_of_old_topic(tmp_path):
    summarize = runpy.run_path(
        str(Path(__file__).resolve().parents[1] / "scripts/summarize_japanese_authoring.py")
    )["summarize"]
    root, index = fixture_release(tmp_path)
    evidence = json.loads(index.read_text(encoding="utf-8"))
    entry = evidence["records"][0]
    pid = entry["id"]
    entry.update(
        kind="existing_id_individually_reauthored_independent_ai_review",
        reviewed_hash=entry["final_hash"],
    )
    index.write_text(json.dumps(evidence), encoding="utf-8")
    quality = root / "quality"
    quality.mkdir()
    index = index.rename(quality / "review-index.json")
    (quality / "old-authoring.json").write_text(
        json.dumps({"records": [{"problem_id": pid, "topic": "old topic"}]}),
        encoding="utf-8",
    )
    replacement = quality / "baseline-replacements/peer-authoring.json"
    replacement.parent.mkdir()
    authored = {"id": pid, "authored_hash": entry["reviewed_hash"], "topic": "new topic"}
    document = {"authoring": {"records": [authored]}}
    replacement.write_text(json.dumps(document), encoding="utf-8")
    report = summarize(root, index)
    assert report["current_reauthored_existing_authoring_hashes_verified"] == 1
    assert report["descriptors_by_type"]["single_turn"]["topic"]["most_common_raw_labels"] == {
        "new topic": 1
    }
    authored["authored_hash"] = "0" * 64
    replacement.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError, match="Replacement authoring hash"):
        summarize(root, index)
    replacement.unlink()
    with pytest.raises(ValueError, match="Missing current replacement"):
        summarize(root, index)
