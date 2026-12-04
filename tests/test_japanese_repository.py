"""Repository delivery contracts, including real fixed release hashes."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from test_japanese import write_corpus
from typer.testing import CliRunner

from llm_benchmark.api import create_app
from llm_benchmark.cli import app
from llm_benchmark.domain import canonical, digest
from llm_benchmark.japanese import build_japanese_set
from llm_benchmark.japanese_repository import (
    dataset_root,
    import_repository_corpus,
    repository_corpora,
)
from llm_benchmark.japanese_schema import JapaneseConfig, Manifest
from llm_benchmark.storage import Store


def test_all_releases_preserve_files_and_latest_freeze(tmp_path, monkeypatch):
    root = dataset_root()
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.rglob("*.jsonl")}
    monkeypatch.chdir(tmp_path)
    entries = repository_corpora()
    assert [(e["key"], e["count"]) for e in entries] == [
        ("ja-pilot@0.2.0", 100),
        ("ja-pilot@0.3.0", 100),
        ("ja-expanded@0.1.0", 1000),
    ]
    db = Store(tmp_path / "local")
    for entry in entries:
        result = import_repository_corpus(db, entry["key"])
        assert result == import_repository_corpus(db, entry["key"])
        assert result["manifest_hash"] == entry["manifest_hash"]
        assert result["report"]["count"] == entry["count"]
    assert not (tmp_path / "local/corpus-inbox").exists()
    frozen = build_japanese_set(
        db,
        JapaneseConfig(
            corpus_key="ja-expanded@0.1.0", count=1000, seed=20261204, allow_unreviewed=True
        ),
    )
    assert frozen.set_hash == "e08b17f5ecbc2184d2a9f6d583ecbb4693e9270a9d42df8f1c1ee02411ae8abd"
    assert len(frozen.problems) == 1150
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before}
    assert {r["key"]: r["manifest_hash"] for r in catalog["datasets"]} == {
        "ja-pilot@0.2.0": "9ca9eb33e93b1492378945a17bc9c5b0daa3b6d2ea65227cf7264d5385412624",
        "ja-pilot@0.3.0": "94ab50f62efa36d3b28ddac0fdf9cf0e96074e5d252b2aa9e2902658da15775b",
        "ja-expanded@0.1.0": "36bc9b559bb0b04f3ccd12e5b6884681b6e9dd83fa8770ca2667f973096b8178",
    }


def fixture_catalog(tmp_path):
    root = tmp_path / "repository"
    path = write_corpus(root / "fixture")
    raw = (path / "manifest.json").read_bytes()
    manifest = Manifest.model_validate_json(raw)
    entry = {
        "key": "artificial@test",
        "manifest": "fixture/manifest.json",
        "count": 4,
        "schema_version": "1.0.0",
        "rubric_version": "1.0.0",
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "manifest_hash": digest(manifest.model_dump()),
    }
    catalog = {
        "format": "forge-japanese-repository-v1",
        "purpose": "evaluation_only",
        "default": entry["key"],
        "datasets": [entry],
    }
    (root / "catalog.json").write_text(canonical(catalog), encoding="utf-8")
    return root, catalog


@pytest.mark.parametrize("mutation", ["path", "hash", "duplicate", "identity"])
def test_catalog_rejects_mismatch_and_traversal(tmp_path, mutation):
    root, catalog = fixture_catalog(tmp_path)
    entry = catalog["datasets"][0]
    if mutation == "path":
        entry["manifest"] = "../manifest.json"
    if mutation == "hash":
        entry["manifest_sha256"] = "0" * 64
    if mutation == "duplicate":
        catalog["datasets"].append(entry.copy())
    if mutation == "identity":
        entry["key"] = "other@test"
    (root / "catalog.json").write_text(canonical(catalog), encoding="utf-8")
    with pytest.raises(ValueError):
        repository_corpora(root)


def test_part_tampering_rolls_back_and_unknown_keys_rejected(tmp_path):
    root, _ = fixture_catalog(tmp_path)
    path = root / "fixture/single_turn.jsonl"
    path.write_bytes(path.read_bytes() + b" ")
    db = Store(tmp_path / "db")
    with pytest.raises(ValueError):
        import_repository_corpus(db, "artificial@test", root)
    with db.connection() as con:
        assert con.execute("SELECT count(*) FROM japanese_corpora").fetchone()[0] == 0
    with pytest.raises(ValueError):
        import_repository_corpus(db, "../../private", root)


def test_repository_api_and_cli_without_local_corpus_files(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    with TestClient(create_app(data), base_url="http://127.0.0.1") as client:
        assert len(client.get("/api/japanese/repository").json()) == 3
        response = client.post(
            "/api/japanese/repository/import", json={"corpus_key": "ja-pilot@0.3.0"}
        )
        assert response.status_code == 200
        assert response.json()["report"]["count"] == 100
        assert (
            client.post(
                "/api/japanese/repository/import", json={"corpus_key": "unknown@v1"}
            ).status_code
            == 422
        )
    runner = CliRunner()
    assert len(json.loads(runner.invoke(app, ["corpus-repository-list"]).stdout)) == 3
    result = runner.invoke(app, ["corpus-repository-import"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["report"]["count"] == 1000
    assert runner.invoke(app, ["corpus-repository-import", "missing@v1"]).exit_code != 0
    assert not (data / "corpus-inbox").exists()


def test_windows_autocrlf_checkout_preserves_cataloged_bytes(tmp_path):
    import subprocess

    root = dataset_root().parents[1]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-checkout", "--no-hardlinks", str(root), str(clone)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=true", "checkout", "--quiet", "--detach", commit],
        cwd=clone,
        check=True,
        capture_output=True,
    )
    entries = repository_corpora(clone / "datasets/japanese")
    assert len(entries) == 3
    for entry in entries:
        path = clone / "datasets/japanese" / entry["manifest"]
        manifest = json.loads(path.read_text(encoding="utf-8"))
        for part in manifest["files"]:
            assert (
                hashlib.sha256((path.parent / part["path"]).read_bytes()).hexdigest()
                == part["sha256"]
            )


def test_bundled_data_available_on_startup_and_cli_without_import(tmp_path, monkeypatch):
    data = tmp_path / "web"
    with TestClient(create_app(data), base_url="http://127.0.0.1") as client:
        with Store(data).connection() as con:
            assert con.execute("SELECT count(*) FROM japanese_items").fetchone()[0] == 1200
        entries = client.get("/api/japanese/corpora").json()
        assert next(e for e in entries if e["default"])["key"] == "ja-expanded@0.1.0"
        assert client.get("/api/japanese/corpora").json() == entries
    cli_data = tmp_path / "cli"
    monkeypatch.setenv("FORGE_DATA_DIR", str(cli_data))
    config = tmp_path / "config.json"
    config.write_text(
        JapaneseConfig(
            corpus_key="ja-expanded@0.1.0", count=1000, seed=20261204, allow_unreviewed=True
        ).model_dump_json(),
        encoding="utf-8",
    )
    result = CliRunner().invoke(app, ["japanese-set", str(config)])
    assert result.exit_code == 0
    assert (
        json.loads(result.stdout)["set_hash"]
        == "e08b17f5ecbc2184d2a9f6d583ecbb4693e9270a9d42df8f1c1ee02411ae8abd"
    )


def test_automatic_setup_does_not_reimport_or_hide_tampering(tmp_path, monkeypatch):
    from llm_benchmark.japanese_repository import ensure_repository_corpora

    root, _ = fixture_catalog(tmp_path)
    db = Store(tmp_path / "db")
    ensure_repository_corpora(db, root)

    def unexpected(*args, **kwargs):
        pytest.fail("Already verified corpus must not be reimported")

    monkeypatch.setattr("llm_benchmark.japanese_repository.import_corpus", unexpected)
    ensure_repository_corpora(db, root)
    p = root / "fixture/single_turn.jsonl"
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError):
        ensure_repository_corpora(db, root)
