"""Offline credential/result guard; repository corpus data is explicitly cataloged.

This catches known formats, not every possible secret or personal detail. It never
prints matched values. Corpus review/ownership checks remain a separate obligation.
"""

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

PATTERNS = [
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(rb"\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    re.compile(rb"\bsk-(?:proj-)?[A-Za-z0-9_-]{30,}\b"),
    re.compile(rb"\bAKIA[A-Z0-9]{16}\b"),
]
FORBIDDEN_NAMES = {"auth.json", "credentials.json", ".env"}
FORBIDDEN_SUFFIXES = {
    ".gguf",
    ".safetensors",
    ".db",
    ".bin",
    ".pt",
    ".pth",
    ".ckpt",
    ".onnx",
    ".pem",
    ".key",
    ".zip",
}
LOCAL_DIRECTORIES = {
    ".benchmark-forge",
    "private-corpora",
    "results",
    "test-results",
    "playwright-report",
    "checkpoints",
}
KINDS = {"single_turn", "multi_turn", "minimal_pair", "response_selection"}


def local_artifact(value) -> bool:
    if isinstance(value, list):
        return any(local_artifact(v) for v in value)
    if not isinstance(value, dict):
        return False
    if (
        (
            isinstance(value.get("type"), str)
            and value["type"] in {"run", "result", "japanese_judgment"}
        )
        or isinstance(value.get("run_id"), str)
        or isinstance(value.get("answer_hash"), str)
        or isinstance(value.get("measurement_kind"), str)
        or (isinstance(value.get("features"), dict) and "japanese" in value["features"])
        or ("answer" in value and "metrics" in value)
        or ("axis_scores" in value and "grader_type" in value)
    ):
        return True
    return any(local_artifact(v) for v in value.values())


def approved_corpus_paths(root: Path) -> set[Path]:
    """Only manifest-listed, hash-verified corpus files qualify for the exception."""
    base = root / "datasets/japanese"
    catalog = base / "catalog.json"
    if not catalog.exists():
        return set()
    approved = set()
    doc = json.loads(catalog.read_text(encoding="utf-8"))
    if doc["format"] != "forge-japanese-repository-v1" or doc["purpose"] != "evaluation_only":
        raise ValueError("catalog")
    for entry in doc["datasets"]:
        rel = PurePosixPath(entry["manifest"])
        if rel.is_absolute() or ".." in rel.parts or "\\" in str(rel) or ":" in str(rel):
            raise ValueError("catalog path")
        manifest_path = base / str(rel)
        if manifest_path.is_symlink() or not manifest_path.resolve().is_relative_to(base.resolve()):
            raise ValueError("manifest boundary")
        raw = manifest_path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry["manifest_sha256"]:
            raise ValueError("manifest hash")
        manifest = json.loads(raw)
        if manifest["corpus_id"] + "@" + manifest["version"] != entry["key"]:
            raise ValueError("catalog identity")
        approved.add(manifest_path)
        for part in manifest["files"]:
            rel = PurePosixPath(part["path"])
            if rel.is_absolute() or ".." in rel.parts or "\\" in str(rel) or ":" in str(rel):
                raise ValueError("part path")
            path = manifest_path.parent / str(rel)
            if not path.resolve().is_relative_to(base.resolve()) or any(
                p.is_symlink() for p in [path, *path.parents] if p != root.parent
            ):
                raise ValueError("part boundary")
            data = path.read_bytes()
            if len(data) != part["bytes"] or hashlib.sha256(data).hexdigest() != part["sha256"]:
                raise ValueError("part hash")
            approved.add(path)
    return approved


def contact_detail(data: bytes) -> bool:
    for email in re.findall(rb"[A-Za-z0-9_.+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", data):
        domain = email.decode("ascii").lower()
        if domain not in {"example.com", "example.org", "example.net"} and not domain.endswith(
            (".invalid", ".test", ".example")
        ):
            return True
    return bool(re.search(rb"\b0\d{1,3}[- ]\d{2,4}[- ]\d{4}\b", data))


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    try:
        approved = approved_corpus_paths(root)
    except (ValueError, OSError, KeyError, TypeError):
        print("Credential/artifact guard failed: datasets/japanese/catalog.json", file=sys.stderr)
        return 1
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=root
    ).split(b"\0")
    failures = set()
    count = 0
    for raw in paths:
        if not raw:
            continue
        path = root / raw.decode()
        relative = path.relative_to(root)
        if not path.exists():
            continue
        count += 1
        if path.is_symlink():
            failures.add(str(relative))
            continue
        if not path.is_file():
            continue
        if (
            path.name in FORBIDDEN_NAMES
            or (path.name.startswith(".env.") and path.name != ".env.example")
            or path.suffix in FORBIDDEN_SUFFIXES
            or ".sqlite" in path.name
            or set(relative.parts) & LOCAL_DIRECTORIES
        ):
            failures.add(str(relative))
            continue
        data = path.read_bytes()
        if relative.parts[:2] == ("datasets", "japanese") and contact_detail(data):
            failures.add(str(relative))
        if any(pattern.search(data) for pattern in PATTERNS):
            failures.add(str(relative))
        if path.suffix not in {".json", ".jsonl"}:
            continue
        try:
            records = (
                [json.loads(line) for line in data.decode("utf-8").splitlines()]
                if path.suffix == ".jsonl"
                else [json.loads(data)]
            )
        except (ValueError, UnicodeError):
            if path in approved:
                failures.add(str(relative))
            continue
        for record in records:
            if local_artifact(record):
                failures.add(str(relative))
            if not isinstance(record, dict):
                continue
            corpus = (
                record.get("purpose") == "evaluation_only"
                and record.get("provenance", {}).get("source_type") != "synthetic_fixture"
            )
            manifest = record.get("format") == "forge-japanese-corpus-v1"
            if manifest or (corpus and path.suffix == ".jsonl"):
                if path not in approved:
                    failures.add(str(relative))
                elif (
                    corpus
                    and not manifest
                    and (record.get("type") not in KINDS or record.get("language") != "ja")
                ):
                    failures.add(str(relative))
    if failures:
        for path in sorted(failures):
            print(f"Credential/artifact guard failed: {path}", file=sys.stderr)
        return 1
    print(f"Credential/artifact guard: {count} repository files checked; no known patterns found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
