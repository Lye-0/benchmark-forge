"""Check the current shards, or update their inventory under a new corpus version.

Never rewrites JSONL or reorders existing shards. A published version is immutable.
Run with uv run python scripts/update_japanese_manifest.py [--write --version X].
"""

import argparse
import hashlib
from pathlib import Path

from llm_benchmark.domain import canonical
from llm_benchmark.holdout import strict_json
from llm_benchmark.japanese import safe_file
from llm_benchmark.japanese_repository import dataset_root
from llm_benchmark.japanese_schema import RECORD, Manifest, Part

FOLDERS = {
    "single-turn": "single_turn",
    "multi-turn": "multi_turn",
    "minimal-pair": "minimal_pair",
    "response-selection": "response_selection",
}


def update(root: Path, version: str | None = None) -> Manifest:
    path = safe_file(root, "manifest.json")
    manifest = Manifest.model_validate(strict_json(path.read_text(encoding="utf-8")))
    found = {
        p.relative_to(root).as_posix()
        for folder in FOLDERS
        for p in (root / folder).glob("*.jsonl")
    }
    ordered = [p.path for p in manifest.files if p.path in found]
    ordered += sorted(found - set(ordered))
    parts = []
    seen = set()
    for name in ordered:
        file = safe_file(root, name)
        data = file.read_bytes()
        kind = FOLDERS[name.split("/")[0]]
        rows = data.splitlines()
        for raw in rows:
            record = RECORD.validate_python(strict_json(raw.decode("utf-8")), strict=True)
            if (
                record.type != kind
                or record.schema_version != manifest.schema_version
                or record.problem_id in seen
            ):
                raise ValueError("Record type/schema/ID mismatch")
            seen.add(record.problem_id)
        parts.append(
            Part(
                path=name,
                type=kind,
                count=len(rows),
                bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
            )
        )
    value = manifest.model_dump()
    value["files"] = [part.model_dump() for part in parts]
    if version is not None:
        if version == manifest.version:
            raise ValueError("Use a new corpus version; existing releases are immutable")
        value["version"] = version
    result = Manifest.model_validate(value)
    if version is None and result != manifest:
        raise ValueError(
            "Manifest differs from shards; publish a new version with --write --version"
        )
    if version is not None:
        path.write_bytes((canonical(result.model_dump()) + "\n").encode("utf-8"))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=dataset_root())
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--version")
    args = parser.parse_args()
    if args.write != bool(args.version):
        parser.error("--write and --version must be specified together")
    manifest = update(args.root, args.version)
    print(
        f"{manifest.corpus_id}@{manifest.version}: {sum(p.count for p in manifest.files)} records verified"
    )


if __name__ == "__main__":
    main()
