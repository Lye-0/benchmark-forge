"""Summarize recorded authoring descriptors; do not infer missing semantic labels.

Legacy descriptions remain historical. Raw wording is not a normalized diversity
measure, and distinct labels do not prove distinct conversations.
"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from llm_benchmark.domain import digest
from llm_benchmark.japanese import safe_file
from llm_benchmark.japanese_repository import dataset_root
from llm_benchmark.japanese_schema import Manifest

FIELDS = {
    "topic": ["topic"],
    "purpose": ["purpose", "evaluation_objective", "evaluation_purpose"],
    "style": ["style"],
    "relationship": ["relationship"],
    "structure": [
        "structure",
        "new_structure_signature",
        "structure_signature",
        "structural_signature",
    ],
}


def summarize(root: Path, review_index: Path) -> dict:
    manifest = Manifest.model_validate_json(safe_file(root, "manifest.json").read_bytes())
    current = {}
    for part in manifest.files:
        for line in safe_file(root, part.path).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            if row["problem_id"] in current:
                raise ValueError("Duplicate corpus ID")
            current[row["problem_id"]] = row
    index = json.loads(review_index.read_text(encoding="utf-8"))
    reviews = {r["id"]: r for r in index["records"]}
    if set(reviews) != set(current):
        raise ValueError("Review index must cover current corpus")
    metadata = {}
    for path in sorted((root / "quality").glob("*-authoring.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        entries = document["records"] if isinstance(document, dict) else document
        for entry in entries:
            pid = entry.get("problem_id")
            if pid in current:
                if pid in metadata and "-replacement-" not in path.name:
                    raise ValueError("Duplicate legacy authoring ID")
                metadata[pid] = (
                    entry,
                    "historical_legacy_replacement_descriptors"
                    if "-replacement-" in path.name
                    else "historical_legacy_descriptors",
                )
    for path in sorted(review_index.parent.glob("authoring/*.json")):
        for entry in json.loads(path.read_text(encoding="utf-8"))["records"]:
            pid = entry["id"]
            if pid not in current:
                raise ValueError("Unlisted authoring ID")
            if pid in metadata:
                raise ValueError("Duplicate authoring ID")
            if entry["authored_hash"] != reviews[pid]["reviewed_hash"]:
                raise ValueError("Authoring record hash differs from independently read draft")
            metadata[pid] = (entry, "current_release_new_authoring")
    for path in sorted(review_index.parent.glob("baseline-replacements/*-authoring.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        for entry in document["authoring"]["records"]:
            pid = entry["id"]
            if pid not in current or reviews[pid].get("kind") != (
                "existing_id_individually_reauthored_independent_ai_review"
            ):
                raise ValueError("Unlisted or non-replacement authoring ID")
            if pid in metadata and not metadata[pid][1].startswith("historical_legacy"):
                raise ValueError("Duplicate current replacement authoring ID")
            if entry["authored_hash"] != reviews[pid]["reviewed_hash"]:
                raise ValueError("Replacement authoring hash differs from independently read draft")
            metadata[pid] = (entry, "current_release_reauthored_existing_id")
    for pid, review in reviews.items():
        if review.get("kind") == "new_individually_authored_independent_ai_review" and (
            pid not in metadata or metadata[pid][1] != "current_release_new_authoring"
        ):
            raise ValueError("Missing current authoring evidence")
        if review.get("kind") == ("existing_id_individually_reauthored_independent_ai_review") and (
            pid not in metadata or metadata[pid][1] != "current_release_reauthored_existing_id"
        ):
            raise ValueError("Missing current replacement authoring evidence")
    values = defaultdict(lambda: defaultdict(Counter))
    coverage = defaultdict(Counter)
    for pid, row in current.items():
        kind = row["type"]
        entry, origin = metadata.get(pid, ({}, "missing_legacy_metadata"))
        coverage[kind][origin] += 1
        for field, aliases in FIELDS.items():
            value = next((entry[key] for key in aliases if entry.get(key)), None)
            values[kind][field][value if isinstance(value, str) else "<unknown>"] += 1
    return {
        "purpose": "evaluation_only",
        "corpus": manifest.corpus_id + "@" + manifest.version,
        "manifest_hash": digest(manifest.model_dump()),
        "count": len(current),
        "current_new_authoring_hashes_verified": sum(
            origin == "current_release_new_authoring" for _, origin in metadata.values()
        ),
        "current_reauthored_existing_authoring_hashes_verified": sum(
            origin == "current_release_reauthored_existing_id" for _, origin in metadata.values()
        ),
        "descriptor_provenance_by_type": {k: dict(v) for k, v in coverage.items()},
        "descriptors_by_type": {
            kind: {
                field: {
                    "known": sum(counts.values()) - counts["<unknown>"],
                    "unknown": counts["<unknown>"],
                    "distinct_raw_known_labels": len(set(counts) - {"<unknown>"}),
                    "most_common_raw_labels": dict(counts.most_common(30)),
                }
                for field, counts in groups.items()
            }
            for kind, groups in values.items()
        },
        "limits": [
            "No missing topic/style/relationship is inferred from problem text or tags.",
            "Legacy descriptors are historical, not a new claim that all metadata was reannotated.",
            "Raw descriptions are not a normalized taxonomy; lexical variety alone is not semantic diversity.",
            "Full per-record descriptors remain in authoring evidence. Top30 is a descriptive summary, not exhaustive categorization.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=dataset_root())
    parser.add_argument("--review-index", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = summarize(args.root, args.review_index)
    with args.output.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(f"Recorded authoring descriptors summarized for {report['count']} corpus records")


if __name__ == "__main__":
    main()
