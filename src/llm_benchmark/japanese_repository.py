"""Versioned repository corpora, imported in place through the existing validator."""

import hashlib
from pathlib import Path

from llm_benchmark.domain import digest
from llm_benchmark.holdout import strict_json
from llm_benchmark.japanese import import_corpus, safe_file
from llm_benchmark.japanese_schema import Manifest
from llm_benchmark.storage import Store


def dataset_root() -> Path:
    return Path(__file__).resolve().parents[2] / "datasets" / "japanese"


def repository_corpora(root: Path | None = None) -> list[dict]:
    root = root if root is not None else dataset_root()
    if not root.exists():
        return []  # A standalone wheel may not be accompanied by the repository.
    try:
        catalog_path = safe_file(root, "catalog.json")
        if root.is_symlink() or catalog_path.stat().st_size > 100_000:
            raise ValueError("catalog path/size")
        catalog = strict_json(catalog_path.read_text(encoding="utf-8"))
        if (
            catalog["format"] != "forge-japanese-repository-v1"
            or catalog["purpose"] != "evaluation_only"
        ):
            raise ValueError("catalog format")
        items = catalog["datasets"]
        if not isinstance(items, list) or not 1 <= len(items) <= 100:
            raise ValueError("catalog count")
        result = []
        for entry in items:
            path = safe_file(root, entry["manifest"])
            if path.stat().st_size > 100_000:
                raise ValueError("manifest size")
            raw = path.read_bytes()
            manifest = Manifest.model_validate(strict_json(raw.decode("utf-8")))
            key = manifest.corpus_id + "@" + manifest.version
            count = sum(part.count for part in manifest.files)
            if (
                key != entry["key"]
                or count != entry["count"]
                or manifest.schema_version != entry["schema_version"]
                or manifest.rubric_version != entry["rubric_version"]
                or hashlib.sha256(raw).hexdigest() != entry["manifest_sha256"]
                or digest(manifest.model_dump()) != entry["manifest_hash"]
            ):
                raise ValueError("catalog integrity")
            result.append(
                {
                    "key": key,
                    "count": count,
                    "manifest": entry["manifest"],
                    "manifest_hash": entry["manifest_hash"],
                    "schema_version": manifest.schema_version,
                    "rubric_version": manifest.rubric_version,
                    "publication": "repository",
                    "default": key == catalog["default"],
                }
            )
        if len({r["key"] for r in result}) != len(result) or not any(r["default"] for r in result):
            raise ValueError("duplicate/default catalog key")
        return result
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("リポジトリのデータセットカタログを確認してください") from exc


def import_repository_corpus(
    store: Store, key: str | None = None, root: Path | None = None
) -> dict:
    root = root if root is not None else dataset_root()
    entries = repository_corpora(root)
    entry = next(
        (r for r in entries if (r["key"] == key if key is not None else r["default"])), None
    )
    if entry is None:
        raise ValueError("リポジトリに指定したコーパス版がありません")
    return import_corpus(store, safe_file(root, entry["manifest"]))


def ensure_repository_corpora(store: Store, root: Path | None = None) -> list[dict]:
    """Make bundled releases available automatically; never replace a stored version."""
    from llm_benchmark.japanese import corpora

    root = root if root is not None else dataset_root()
    entries = repository_corpora(root)
    known = {c["key"]: c["manifest_hash"] for c in corpora(store)}
    for entry in entries:
        if entry["key"] in known:
            if known[entry["key"]] != entry["manifest_hash"]:
                raise ValueError("保存済みコーパス版と同梱データのハッシュが異なります")
            manifest = Manifest.model_validate_json(safe_file(root, entry["manifest"]).read_bytes())
            for part in manifest.files:
                path = safe_file((root / entry["manifest"]).parent, part.path)
                if (
                    path.stat().st_size != part.bytes
                    or hashlib.sha256(path.read_bytes()).hexdigest() != part.sha256
                ):
                    raise ValueError("同梱データのハッシュを確認してください")
        else:
            import_corpus(store, safe_file(root, entry["manifest"]))
    return entries
