"""Offline release gate: physical integrity, schema, review-index and distributions.

This verifies recorded evidence and candidates, not human language quality or
absence of semantic duplicates. No target-model or judge inference is performed.
"""

import argparse
import copy
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

import jsonschema

from llm_benchmark.domain import digest
from llm_benchmark.holdout import strict_json
from llm_benchmark.japanese import safe_file
from llm_benchmark.japanese_repository import dataset_root
from llm_benchmark.japanese_schema import RECORD, Manifest

REVIEW_CHAIN_KINDS = {
    "new_individually_authored_independent_ai_review",
    "existing_id_individually_reauthored_independent_ai_review",
}


def validate(root: Path, expected: int, review_index: Path | None = None) -> dict:
    manifest_raw = safe_file(root, "manifest.json").read_bytes()
    manifest = Manifest.model_validate(strict_json(manifest_raw.decode("utf-8")))
    schema_root = Path(__file__).resolve().parents[1] / "docs/japanese/schemas"
    validator = jsonschema.Draft202012Validator(
        json.loads((schema_root / "record.schema.json").read_text(encoding="utf-8"))
    )
    rows = []
    by_type = Counter()
    by_category = defaultdict(Counter)
    bands = defaultdict(Counter)
    modes = Counter()
    refs = defaultdict(Counter)
    axes = defaultdict(Counter)
    mp = Counter()
    knowledge = defaultdict(Counter)
    ids = set()
    inputs = {}
    repeated_inputs = []
    part_paths = set()
    review = {}
    transitions = {}
    review_documents = {}
    chains_verified = 0
    if review_index:
        index_document = json.loads(review_index.read_text(encoding="utf-8"))
        evidence = index_document["records"]
        for name in index_document.get("metadata_transitions", []):
            document = json.loads(safe_file(root / "quality", name).read_text(encoding="utf-8"))
            for transition in document["records"]:
                pid = transition["id"]
                if pid in transitions:
                    raise ValueError("Duplicate metadata transition")
                provenance = document["draft_provenance_versions"][
                    transition["draft_provenance_hash"]
                ]
                if digest(provenance) != transition["draft_provenance_hash"]:
                    raise ValueError("Draft provenance hash mismatch")
                transitions[pid] = (transition, provenance)
        if len({e["id"] for e in evidence}) != len(evidence):
            raise ValueError("Duplicate review-index IDs")
        review = {e["id"]: e for e in evidence}
    for part in manifest.files:
        path = safe_file(root, part.path)
        part_paths.add(path.resolve())
        raw = path.read_bytes()
        if len(raw) != part.bytes or hashlib.sha256(raw).hexdigest() != part.sha256:
            raise ValueError("Part integrity")
        lines = raw.splitlines()
        if len(lines) != part.count:
            raise ValueError("Part count")
        for line in lines:
            r = strict_json(line.decode("utf-8"))
            RECORD.validate_python(r, strict=True)
            validator.validate(r)
            if (
                r["type"] != part.type
                or r["schema_version"] != manifest.schema_version
                or r["problem_id"] in ids
            ):
                raise ValueError("Record type/schema/ID")
            if r["provenance"]["validation_status"] != "ai_reviewed" or r["provenance"].get(
                "human_reviewers", []
            ):
                raise ValueError("Only AI-reviewed release records; no human review claimed")
            if r.get("empirical_difficulty") is not None:
                raise ValueError("Empirical calibration not performed")
            if (
                manifest.corpus_id == "ja-conversation"
                and r["provenance"]["source_type"] == "synthetic_fixture"
            ):
                raise ValueError("Synthetic fixtures must not enter the actual release")
            pid = r["problem_id"]
            ids.add(pid)
            if review_index and (
                pid not in review
                or review[pid]["final_hash"] != digest(r)
                or review[pid]["judgment"] != "accept"
            ):
                raise ValueError("Missing/stale/nonaccepted review evidence")
            if review_index and review[pid].get("kind") in REVIEW_CHAIN_KINDS:
                entry = review[pid]
                if pid not in transitions:
                    raise ValueError("Missing draft-to-release metadata transition")
                transition, provenance = transitions[pid]
                draft = copy.deepcopy(r)
                draft["provenance"] = provenance
                if (
                    transition["reviewed_hash"] != entry["reviewed_hash"]
                    or transition["final_hash"] != entry["final_hash"]
                    or digest(draft) != entry["reviewed_hash"]
                    or provenance["validation_status"] != "unreviewed"
                ):
                    raise ValueError("Draft-to-release semantic/review hash mismatch")
                name = entry["evidence"]
                if name not in review_documents:
                    document = json.loads(
                        safe_file(root / "quality", name).read_text(encoding="utf-8")
                    )
                    entries = document["final_records"]
                    if len({e["id"] for e in entries}) != len(entries):
                        raise ValueError("Duplicate independent review IDs")
                    review_documents[name] = (document, {e["id"]: e for e in entries})
                document, reviewed = review_documents[name]
                decision = reviewed.get(pid, {})

                def identity(value):
                    return value.strip().split()[0].rsplit("/", 1)[-1]

                actual_reviewer = decision.get("reviewer", document["reviewer"])
                if decision.get("source_id"):
                    source_draft = copy.deepcopy(draft)
                    source_draft["problem_id"] = decision["source_id"]
                    source_draft["provenance"]["batch_id"] = decision.get("source_batch_id")
                    if digest(source_draft) != decision.get("source_reviewed_hash"):
                        raise ValueError("Original reviewed draft ID assignment mismatch")
                if (
                    actual_reviewer != entry["reviewer"]
                    or identity(actual_reviewer) == identity(provenance["creator"])
                    or decision.get("reviewed_hash") != entry["reviewed_hash"]
                    or decision.get("judgment") != "accept"
                    or not decision.get("basis", "").strip()
                ):
                    raise ValueError("Independent review decision/identity mismatch")
                chains_verified += 1
            fingerprint = digest(r["input"])
            if fingerprint in inputs:
                repeated_inputs.append([inputs[fingerprint], pid])
            inputs[fingerprint] = pid
            kind = r["type"]
            by_type[kind] += 1
            by_category[kind][r["category_id"]] += 1
            bands[kind][str(min(4, int(r["target_difficulty"] // 20)))] += 1
            knowledge[kind][r["knowledge_dependency"]] += 1
            e = r["evaluation"]
            if kind in {"single_turn", "multi_turn"}:
                refs[kind][str(len(e["reference_answers"]))] += 1
                axes[kind].update(e["axes"])
            if kind == "multi_turn":
                n = len(r["input"]["messages"])
                modes[
                    "3"
                    if n == 3
                    else "5-7"
                    if n <= 7
                    else "9-15"
                    if n <= 15
                    else "17-31"
                    if n <= 31
                    else "33+"
                ] += 1
            if kind == "minimal_pair":
                mp[e["contrast"]["expected_relation"]] += 1
                mp[
                    "role_history"
                    if all(len(c["messages"]) > 1 for c in r["input"]["cases"])
                    else "single_message"
                ] += 1
            if kind == "response_selection" and e.get("partial_scores_calibrated", False):
                raise ValueError("RS partial-score calibration has not been performed")
            if kind == "response_selection" and set(e["option_scores"].values()) - {
                0,
                0.25,
                0.5,
                0.75,
                1,
            }:
                raise ValueError("Release RS partial scores use five declared levels")
            rows.append(r)
    if len(rows) != expected or sum(p.count for p in manifest.files) != expected:
        raise ValueError("Gate count does not match actual records")
    physical = {p.resolve() for p in root.rglob("*.jsonl")}
    if physical != part_paths:
        raise ValueError("Unlisted/duplicate dataset files")
    if repeated_inputs:
        raise ValueError("Exact duplicate input")
    if set(transitions) != {
        pid for pid, entry in review.items() if entry.get("kind") in REVIEW_CHAIN_KINDS
    }:
        raise ValueError("Metadata transitions must cover new reviewed records exactly")
    if review_index and set(review) != ids:
        raise ValueError("Review index must cover this release exactly")
    return {
        "purpose": "evaluation_only",
        "corpus": manifest.corpus_id + "@" + manifest.version,
        "count": len(rows),
        "inference_cases": len(rows) + by_type["minimal_pair"],
        "types": dict(by_type),
        "categories_by_type": {k: dict(v) for k, v in by_category.items()},
        "difficulty_bands_by_type": {k: dict(v) for k, v in bands.items()},
        "knowledge_by_type": {k: dict(v) for k, v in knowledge.items()},
        "reference_counts_by_type": {k: dict(v) for k, v in refs.items()},
        "selected_axes_by_type": {k: dict(v) for k, v in axes.items()},
        "mt_history_buckets": dict(modes),
        "mp": dict(mp),
        "manifest_hash": digest(manifest.model_dump()),
        "manifest_sha256": hashlib.sha256(manifest_raw).hexdigest(),
        "parts": len(manifest.files),
        "schema_validated": len(rows),
        "recorded_accepted_review_hashes_verified": len(review),
        "draft_to_release_independent_review_chains_verified": chains_verified,
        "human_reviewed": 0,
        "empirically_calibrated": 0,
        "real_model_inferences": 0,
        "limits": [
            "Structural checks and review hashes do not prove semantic uniqueness or human language quality.",
            "AI review is not human review; authored difficulty is not empirical calibration.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=dataset_root())
    parser.add_argument("--expected", type=int, required=True)
    parser.add_argument("--review-index", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.root, args.expected, args.review_index)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(
        f"{result['corpus']}: {result['count']} records / {result['inference_cases']} inference cases verified"
    )


if __name__ == "__main__":
    main()
