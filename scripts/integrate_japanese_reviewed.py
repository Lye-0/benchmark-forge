"""Append any number of hash-reviewed Japanese drafts to a new corpus version.

The authoring directory has batches/<batch>/{draft.jsonl,authoring.json} and
reviews/<batch>.json. Run without --apply first; validation is always performed
on a temporary copy. Actual evaluations and private data are never imported.
"""

import argparse
import copy
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from validate_japanese_release import validate

from llm_benchmark.domain import canonical, digest
from llm_benchmark.japanese_repository import dataset_root
from llm_benchmark.japanese_schema import RECORD, Manifest, Part

QUALITY = "expansion-0.5.0"
FOLDERS = {
    "single_turn": "single-turn",
    "multi_turn": "multi-turn",
    "minimal_pair": "minimal-pair",
    "response_selection": "response-selection",
}


def identity(value):
    return value.strip().split()[0].rsplit("/", 1)[-1]


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def integrate(authoring_root, batches, version, expected, apply=False):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Version must be a new numeric semantic version")
    if expected < 1 or not batches or len(set(batches)) != len(batches):
        raise ValueError("Supply unique batches and a positive expected count")
    root = dataset_root()
    original_manifest = Manifest.model_validate_json((root / "manifest.json").read_bytes())
    if tuple(map(int, version.split("."))) <= tuple(map(int, original_manifest.version.split("."))):
        raise ValueError("Version must be greater than the current corpus version")
    index_path = root / "quality" / QUALITY / "review-index-d.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    existing = {x["id"]: x for x in index["records"]}
    rows = {kind: [] for kind in FOLDERS}
    evidence, transitions, provenances, documents = [], [], {}, {}
    new_ids = set()
    for bid in batches:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", bid):
            raise ValueError("Invalid batch name")
        folder = authoring_root / "batches" / bid
        authoring = json.loads((folder / "authoring.json").read_text(encoding="utf-8"))
        review = json.loads(
            (authoring_root / "reviews" / f"{bid}.json").read_text(encoding="utf-8")
        )
        author_rows = {e["id"]: e for e in authoring["records"]}
        decisions = {e["id"]: e for e in review["final_records"]}
        if len(author_rows) != len(authoring["records"]) or len(decisions) != len(
            review["final_records"]
        ):
            raise ValueError(f"Duplicate author or review IDs: {bid}")
        selected_author, selected_reviews = [], []
        review_name = f"{bid}-v{version}.json"
        for line in (folder / "draft.jsonl").read_text(encoding="utf-8").splitlines():
            draft = json.loads(line)
            RECORD.validate_python(draft, strict=True)
            pid = draft["problem_id"]
            decision = decisions.get(pid)
            if decision is None or decision.get("judgment") != "accept":
                continue
            draft_hash = digest(draft)
            if (
                pid not in author_rows
                or author_rows[pid]["authored_hash"] != draft_hash
                or decision.get("reviewed_hash") != draft_hash
            ):
                raise ValueError(f"Stale author or review hash: {pid}")
            if pid in existing:
                if existing[pid]["reviewed_hash"] != draft_hash:
                    raise ValueError(f"Existing ID has a different reviewed draft: {pid}")
                continue
            if pid in new_ids:
                raise ValueError(f"Duplicate draft ID: {pid}")
            new_ids.add(pid)
            provenance = draft["provenance"]
            reviewer = decision.get("reviewer", review.get("reviewer", ""))
            model = decision.get("reviewer_model", review.get("reviewer_model", "not specified"))
            if (
                not reviewer
                or identity(reviewer) == identity(provenance["creator"])
                or not decision.get("basis", "").strip()
            ):
                raise ValueError(f"Independent individual review required: {pid}")
            if provenance["validation_status"] != "unreviewed" or provenance["human_reviewers"]:
                raise ValueError(
                    f"Draft must be unreviewed and have no claimed human reviewer: {pid}"
                )
            source_id = decision.get("source_id")
            if source_id is not None:
                source_hash = decision.get("source_reviewed_hash")
                source_batch = author_rows[pid].get("source_batch_id")
                if not source_batch:
                    raise ValueError(f"Missing original batch identity: {pid}")
                restored = copy.deepcopy(draft)
                restored["problem_id"] = source_id
                restored["provenance"]["batch_id"] = source_batch
                if (
                    digest(restored) != source_hash
                    or author_rows[pid].get("original_reviewed_hash") != source_hash
                ):
                    raise ValueError(f"ID assignment changed reviewed content: {pid}")
            original_provenance = copy.deepcopy(provenance)
            provenance_hash = digest(original_provenance)
            provenances[provenance_hash] = original_provenance
            draft["provenance"]["validation_status"] = "ai_reviewed"
            draft["provenance"]["review_notes"] = (
                f"Independently AI-reviewed by {reviewer}; actual model: {model}. "
                f"Full current draft hash and acceptance: quality/{QUALITY}/reviews/{review_name}. "
                "Human review 0; empirical difficulty and judge calibration unperformed."
            )
            RECORD.validate_python(draft, strict=True)
            final_hash = digest(draft)
            rows[draft["type"]].append(draft)
            evidence.append(
                {
                    "id": pid,
                    "judgment": "accept",
                    "reviewed_hash": draft_hash,
                    "final_hash": final_hash,
                    "reviewer": reviewer,
                    "reviewer_model": model,
                    "evidence": f"{QUALITY}/reviews/{review_name}",
                    "kind": "new_individually_authored_independent_ai_review",
                    "human_reviewed": False,
                }
            )
            transitions.append(
                {
                    "id": pid,
                    "reviewed_hash": draft_hash,
                    "final_hash": final_hash,
                    "draft_provenance_hash": provenance_hash,
                }
            )
            # Preserve evidence hashes and explicit assignment information, never draft copies.
            selected_author.append(
                {
                    k: v
                    for k, v in author_rows[pid].items()
                    if k not in {"author_revisions", "before_record", "before_authoring"}
                }
            )
            selected_reviews.append(
                {**decision, "source_batch_id": source_batch} if source_id is not None else decision
            )
        if selected_reviews:
            documents[f"authoring/{review_name}"] = {
                "batch_id": bid,
                "author": authoring.get("author"),
                "source_evidence_hash": digest(authoring),
                "records": selected_author,
            }
            documents[f"reviews/{review_name}"] = {
                "batch_id": bid,
                "reviewer": review.get("reviewer"),
                "reviewer_model": review.get("reviewer_model"),
                "source_evidence_hash": digest(review),
                "scope": review.get("scope"),
                "human_reviewed": 0,
                "final_records": selected_reviews,
            }
    if len(evidence) != expected:
        raise ValueError(f"Expected {expected} new accepted drafts; found {len(evidence)}")
    index["scope"] = (
        f"Partial development corpus through version {version}; final 10,000 gate not complete"
    )
    index["records"].extend(evidence)
    transition_file = f"metadata-transition-d-v{version}.json"
    index.setdefault("metadata_transitions", []).append(f"{QUALITY}/{transition_file}")
    with tempfile.TemporaryDirectory(prefix="japanese-reviewed-") as tmp:
        candidate = Path(tmp) / "japanese"
        shutil.copytree(root, candidate)
        parts = []
        for kind, items in rows.items():
            items.sort(key=lambda row: row["problem_id"])
            for offset in range(0, len(items), 200):
                name = f"{FOLDERS[kind]}/{kind}-d-v{version}-{offset // 200 + 1:02d}.jsonl"
                if (candidate / name).exists():
                    raise ValueError(f"Dataset part already exists: {name}")
                data = "".join(
                    canonical(row) + "\n" for row in items[offset : offset + 200]
                ).encode()
                (candidate / name).write_bytes(data)
                parts.append(
                    Part(
                        path=name,
                        type=kind,
                        count=len(items[offset : offset + 200]),
                        bytes=len(data),
                        sha256=hashlib.sha256(data).hexdigest(),
                    ).model_dump()
                )
        updated = original_manifest.model_dump()
        updated["files"].extend(parts)
        updated["version"] = version
        updated["source"] = (
            f"{version} partial development candidate: independently AI-reviewed drafts. "
            "Human review 0; empirical difficulty and real-model judge calibration unperformed. "
            "Not a completed 10,000-record release."
        )
        manifest = Manifest.model_validate(updated)
        (candidate / "manifest.json").write_text(
            canonical(manifest.model_dump()) + "\n", encoding="utf-8"
        )
        quality = candidate / "quality" / QUALITY
        for name, content in documents.items():
            path = quality / name
            if path.exists():
                raise ValueError(f"Evidence file already exists: {path}")
            write_json(path, content)
        write_json(
            quality / transition_file,
            {
                "changes": "provenance review status and note only",
                "draft_provenance_versions": provenances,
                "records": transitions,
            },
        )
        write_json(quality / "review-index-d.json", index)
        result = validate(candidate, len(index["records"]), quality / "review-index-d.json")
        write_json(quality / f"gate-d-v{version}-structure.json", result)
        if apply:
            for path in candidate.rglob("*"):
                if path.is_file():
                    destination = root / path.relative_to(candidate)
                    if not destination.exists() or path.read_bytes() != destination.read_bytes():
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(path, destination)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authoring-root", required=True, type=Path)
    parser.add_argument("--batch", required=True, action="append")
    parser.add_argument("--version", required=True)
    parser.add_argument(
        "--expected", required=True, type=int, help="number of newly accepted records"
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    result = integrate(args.authoring_root, args.batch, args.version, args.expected, args.apply)
    print(json.dumps({"applied": args.apply, "result": result}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
