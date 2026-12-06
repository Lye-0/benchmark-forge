"""Current release delivery, historical restoration and immutable DB compatibility."""

import hashlib
import io
import json
import subprocess
import tarfile

import jsonschema
import pytest
from fastapi.testclient import TestClient
from test_japanese import write_corpus
from typer.testing import CliRunner

from llm_benchmark.api import create_app
from llm_benchmark.cli import app
from llm_benchmark.domain import digest
from llm_benchmark.japanese import build_japanese_set, corpora, import_corpus
from llm_benchmark.japanese_repository import (
    dataset_root,
    ensure_repository_corpora,
    import_repository_corpus,
    repository_corpora,
)
from llm_benchmark.japanese_schema import JapaneseConfig, Manifest
from llm_benchmark.storage import Store

CURRENT = "ja-conversation@0.5.13"
CURRENT_COUNT = 10000
CURRENT_INFERENCE_CASES = 11499
CURRENT_MANIFEST = "ad41353b07d127499589423e3b78c3eedbd35906dfc127167f5764baa7e1a05f"
CURRENT_FREEZE = "17f0fb38de1f91b334807823d92a623ef2e195ef4a29c9bf0bd1b975bf18dc6d"
OLD_FREEZE = "e08b17f5ecbc2184d2a9f6d583ecbb4693e9270a9d42df8f1c1ee02411ae8abd"
LEGACY = [
    (
        "ja-pilot",
        "0.2.0",
        100,
        "89722207c14f2bec2f18c40d2c416f4f78631860fb376847ddf82b273a9b9210",
        "9ca9eb33e93b1492378945a17bc9c5b0daa3b6d2ea65227cf7264d5385412624",
    ),
    (
        "ja-pilot",
        "0.3.0",
        100,
        "913457531c607a4777968a907ec41ac03ff138e99c0125eb04cd2a00e3013511",
        "94ab50f62efa36d3b28ddac0fdf9cf0e96074e5d252b2aa9e2902658da15775b",
    ),
    (
        "ja-expanded",
        "0.1.0",
        1000,
        "aef0cb282094be1dfc2b755d0c892724ea0bc4dad655289e3fdc1457f4d85edd",
        "36bc9b559bb0b04f3ccd12e5b6884681b6e9dd83fa8770ca2667f973096b8178",
    ),
]


@pytest.fixture(scope="session")
def historical_releases(tmp_path_factory):
    """Read real Git tags without changing the checkout or requiring a network."""
    output = tmp_path_factory.mktemp("historical-releases")
    repo = dataset_root().parents[1]
    for corpus_id, version, count, raw_sha, normalized_hash in LEGACY:
        tag = f"dataset/{corpus_id}/v{version}"
        archive = subprocess.check_output(
            ["git", "archive", tag, "datasets/japanese", "docs/japanese"], cwd=repo
        )
        dest = output / corpus_id / version
        with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
            tf.extractall(dest, filter="data")
        root = dest / "datasets/japanese" / corpus_id / version
        raw = (root / "manifest.json").read_bytes()
        manifest = Manifest.model_validate_json(raw)
        assert hashlib.sha256(raw).hexdigest() == raw_sha
        assert digest(manifest.model_dump()) == normalized_hash
        assert sum(p.count for p in manifest.files) == count
        schema_dir = dest / "docs/japanese/schemas"
        suffix = {"1.0.0": "", "1.1.0": "-v2", "1.2.0": "-v3"}[manifest.schema_version]
        schema = json.loads((schema_dir / "record.schema.json").read_text(encoding="utf-8"))
        validator = jsonschema.Draft202012Validator(schema)
        for part in manifest.files:
            body = (root / part.path).read_bytes()
            assert len(body) == part.bytes
            assert hashlib.sha256(body).hexdigest() == part.sha256
            for line in body.splitlines():
                validator.validate(json.loads(line))
        rubric_dir = dest / "docs/japanese/rubrics"
        if suffix:
            rubric_dir /= {"-v2": "v2", "-v3": "v3"}[suffix]
        assert list(rubric_dir.glob("*.json"))
    return output


def test_release_identity_schema_parity_and_freeze(tmp_path, historical_releases):
    root = dataset_root()
    entries = repository_corpora()
    assert [(e["key"], e["count"], e["manifest_hash"]) for e in entries] == [
        (CURRENT, CURRENT_COUNT, CURRENT_MANIFEST)
    ]
    assert not (root / "catalog.json").exists()
    assert not (root / "ja-expanded").exists()
    assert not (root / "ja-pilot").exists()
    manifest = Manifest.model_validate_json((root / "manifest.json").read_bytes())
    old = historical_releases / "ja-expanded/0.1.0/datasets/japanese/ja-expanded/0.1.0"
    previous = Manifest.model_validate_json((old / "manifest.json").read_bytes())
    schema = json.loads(
        (root.parents[1] / "docs/japanese/schemas/record.schema.json").read_text(encoding="utf-8")
    )
    validator = jsonschema.Draft202012Validator(schema)
    # The 20 original shards retain IDs/order; five individually reviewed cases were
    # reauthored. RS061 consequently has a documented design-difficulty exception.
    # 365 of the original 1,000 raw records changed; 635 remain byte-identical.
    changed = 0
    for part, old_part in zip(manifest.files[:20], previous.files, strict=True):
        data = (root / part.path).read_bytes().splitlines()
        old_data = (old / old_part.path).read_bytes().splitlines()
        assert len(data) == len(old_data)
        for line, old_line in zip(data, old_data, strict=True):
            row, old_row = json.loads(line), json.loads(old_line)
            assert row["problem_id"] == old_row["problem_id"]
            if row["problem_id"] == "ja-extended-response_selection-000061":
                assert (old_row["target_difficulty"], row["target_difficulty"]) == (44, 32)
            else:
                assert row["target_difficulty"] == old_row["target_difficulty"]
            changed += line != old_line
    assert changed == 365
    for part in manifest.files:
        for line in (root / part.path).read_bytes().splitlines():
            validator.validate(json.loads(line))
    db = Store(tmp_path / "db")
    result = import_repository_corpus(db)
    assert result == import_repository_corpus(db)
    assert result["report"]["types"] == {
        "single_turn": 4010,
        "multi_turn": 2993,
        "minimal_pair": 1499,
        "response_selection": 1498,
    }
    frozen = build_japanese_set(
        db,
        JapaneseConfig(
            corpus_key=CURRENT, count=CURRENT_COUNT, seed=20261204, allow_unreviewed=True
        ),
    )
    assert frozen.set_hash == CURRENT_FREEZE
    assert len(frozen.problems) == CURRENT_INFERENCE_CASES


def fixture_release(tmp_path):
    return write_corpus(tmp_path / "repository")


@pytest.mark.parametrize("mutation", ["path", "duplicate", "schema", "language", "purpose"])
def test_manifest_rejects_invalid_inventory(tmp_path, mutation):
    root = fixture_release(tmp_path)
    path = root / "manifest.json"
    manifest = json.loads(path.read_bytes())
    if mutation == "path":
        manifest["files"][0]["path"] = "../outside.jsonl"
    if mutation == "duplicate":
        manifest["files"].append(manifest["files"][0].copy())
    if mutation == "schema":
        manifest["schema_version"] = "unknown"
    if mutation == "language":
        manifest["language"] = "en"
    if mutation == "purpose":
        manifest["purpose"] = "training"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_repository_corpora(Store(tmp_path / "db"), root)


def test_part_tampering_rolls_back_and_unknown_keys_rejected(tmp_path):
    root = fixture_release(tmp_path)
    path = root / "single_turn.jsonl"
    path.write_bytes(path.read_bytes() + b" ")
    db = Store(tmp_path / "db")
    with pytest.raises(ValueError):
        import_repository_corpus(db, "artificial@test", root)
    with db.connection() as con:
        assert con.execute("SELECT count(*) FROM japanese_corpora").fetchone()[0] == 0
    with pytest.raises(ValueError):
        import_repository_corpus(db, "../../private", root)


def test_repository_api_cli_and_automatic_startup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("FORGE_DATA_DIR", str(data))
    with TestClient(create_app(data), base_url="http://127.0.0.1") as client:
        assert len(client.get("/api/japanese/repository").json()) == 1
        with Store(data).connection() as con:
            assert con.execute("SELECT count(*) FROM japanese_items").fetchone()[0] == CURRENT_COUNT
        entries = client.get("/api/japanese/corpora").json()
        assert next(e for e in entries if e["default"])["key"] == CURRENT
        assert client.get("/api/japanese/corpora").json() == entries
        assert (
            client.post("/api/japanese/repository/import", json={"corpus_key": CURRENT}).status_code
            == 200
        )
        assert (
            client.post(
                "/api/japanese/repository/import", json={"corpus_key": "unknown@v1"}
            ).status_code
            == 422
        )
    runner = CliRunner()
    assert len(json.loads(runner.invoke(app, ["corpus-repository-list"]).stdout)) == 1
    assert runner.invoke(app, ["corpus-repository-import"]).exit_code == 0
    assert runner.invoke(app, ["corpus-repository-import", "missing@v1"]).exit_code != 0
    assert not (data / "corpus-inbox").exists()
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "fresh-cli"))
    config = tmp_path / "config.json"
    config.write_text(
        JapaneseConfig(
            corpus_key=CURRENT, count=CURRENT_COUNT, seed=20261204, allow_unreviewed=True
        ).model_dump_json(),
        encoding="utf-8",
    )
    result = runner.invoke(app, ["japanese-set", str(config)])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["set_hash"] == CURRENT_FREEZE


def test_existing_db_versions_and_sets_survive(tmp_path, historical_releases):
    db = Store(tmp_path / "existing")
    for corpus_id, version, *_ in LEGACY:
        import_corpus(
            db,
            historical_releases / corpus_id / version / "datasets/japanese" / corpus_id / version,
        )
    old = build_japanese_set(
        db,
        JapaneseConfig(
            corpus_key="ja-expanded@0.1.0", count=1000, seed=20261204, allow_unreviewed=True
        ),
    )
    assert old.set_hash == OLD_FREEZE
    db.save_set(old)
    with db.connection() as con:
        before = {
            table: list(con.execute(f"SELECT * FROM {table}"))
            for table in ["japanese_corpora", "japanese_items", "sets", "set_items"]
        }
    ensure_repository_corpora(db)
    ensure_repository_corpora(db)
    assert len(corpora(db)) == 4
    with db.connection() as con:
        for table, rows in before.items():
            after = list(con.execute(f"SELECT * FROM {table}"))
            assert all(tuple(row) in {tuple(r) for r in after} for row in rows)
        assert (
            con.execute(
                "SELECT count(*) FROM japanese_items WHERE corpus_key=?", (CURRENT,)
            ).fetchone()[0]
            == CURRENT_COUNT
        )
    assert db.get_set(old.set_id) == old
    assert (
        build_japanese_set(
            db,
            JapaneseConfig(
                corpus_key="ja-expanded@0.1.0", count=1000, seed=20261204, allow_unreviewed=True
            ),
        ).set_hash
        == OLD_FREEZE
    )


def test_automatic_setup_reuses_version_and_rejects_tampering(tmp_path, monkeypatch):
    root = fixture_release(tmp_path)
    db = Store(tmp_path / "db")
    ensure_repository_corpora(db, root)

    def unexpected(*args, **kwargs):
        pytest.fail("Already verified corpus must not be reimported")

    monkeypatch.setattr("llm_benchmark.japanese_repository.import_corpus", unexpected)
    ensure_repository_corpora(db, root)
    p = root / "single_turn.jsonl"
    p.write_bytes(p.read_bytes() + b" ")
    with pytest.raises(ValueError):
        ensure_repository_corpora(db, root)
    # Even a self-consistent edited manifest cannot replace the stored identity.
    m = json.loads((root / "manifest.json").read_bytes())
    m["source"] += " changed"
    (root / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(ValueError, match="ハッシュが異なります"):
        ensure_repository_corpora(db, root)


def test_autocrlf_fresh_clone_automatically_builds_set(tmp_path):
    repo = dataset_root().parents[1]
    # Clone HEAD; this also exercises the committed new layout in CI.
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-checkout", "--no-hardlinks", str(repo), str(clone)],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "-c", "core.autocrlf=true", "checkout", "--quiet", "--detach", "HEAD"],
        cwd=clone,
        check=True,
        capture_output=True,
    )
    root = clone / "datasets/japanese"
    entries = ensure_repository_corpora(Store(tmp_path / "clone-db"), root)
    assert [(e["key"], e["count"]) for e in entries] == [(CURRENT, CURRENT_COUNT)]
    frozen = build_japanese_set(
        Store(tmp_path / "clone-db"),
        JapaneseConfig(
            corpus_key=CURRENT, count=CURRENT_COUNT, seed=20261204, allow_unreviewed=True
        ),
    )
    assert frozen.set_hash == CURRENT_FREEZE
    manifest = Manifest.model_validate_json((root / entries[-1]["manifest"]).read_bytes())
    for part in manifest.files:
        assert hashlib.sha256((root / part.path).read_bytes()).hexdigest() == part.sha256


@pytest.mark.asyncio()
async def test_existing_inference_and_scoring_history_is_untouched(tmp_path):
    from test_japanese import execute

    from llm_benchmark.japanese_grading import HumanScore, Judgment, human_score, japanese_summary

    db = Store(tmp_path / "db")
    import_corpus(db, write_corpus(tmp_path / "external-legacy"))
    frozen = build_japanese_set(
        db, JapaneseConfig(corpus_key="artificial@test", count=4, allow_unreviewed=True)
    )
    db.save_set(frozen)
    run_id = await execute(db, frozen)
    index = next(
        i for i, p in enumerate(frozen.problems) if p.grading_type == "japanese.single_turn"
    )
    human_score(
        db,
        run_id,
        index,
        HumanScore(
            edition="fixture-review",
            evaluator="synthetic compatibility test",
            judgment=Judgment(
                axis_scores={"naturalness": 4, "intent": 3}, reason="Synthetic verification only"
            ),
        ),
    )
    before_run = db.run(run_id)
    before_report = japanese_summary(db, run_id, "fixture-review")
    before_archive = list(db.iter_export(run_id))
    ensure_repository_corpora(db)
    assert db.run(run_id) == before_run
    assert japanese_summary(db, run_id, "fixture-review") == before_report
    assert list(db.iter_export(run_id)) == before_archive


def test_manifest_maintenance_requires_new_version_and_keeps_other_shards(tmp_path):
    import runpy
    import shutil

    root = tmp_path / "release"
    shutil.copytree(dataset_root(), root, ignore=shutil.ignore_patterns("quality", "*.md"))
    update = runpy.run_path(str(dataset_root().parents[1] / "scripts/update_japanese_manifest.py"))[
        "update"
    ]
    current = update(root)
    before = {p.path: (root / p.path).read_bytes() for p in current.files}
    part = current.files[0]
    lines = before[part.path].splitlines(keepends=True)
    row = json.loads(lines[0])
    row["target_difficulty"] = 50
    lines[0] = (json.dumps(row, ensure_ascii=False) + "\n").encode()
    (root / part.path).write_bytes(b"".join(lines))
    with pytest.raises(ValueError, match="new version"):
        update(root)
    with pytest.raises(ValueError, match="immutable"):
        update(root, current.version)
    revised = update(root, "0.6.0")
    assert revised.files[0].sha256 != current.files[0].sha256
    assert [p.path for p in revised.files] == [p.path for p in current.files]
    assert all((root / p.path).read_bytes() == before[p.path] for p in revised.files[1:])
    assert update(root) == revised


def test_published_04_tag_preserves_bytes_and_frozen_identity(tmp_path):
    """The audited 0.5 corpus must never relabel an existing 0.4 stored set."""
    archive = subprocess.check_output(
        ["git", "archive", "dataset/ja-conversation/v0.4.0", "datasets/japanese"],
        cwd=dataset_root().parents[1],
    )
    with tarfile.open(fileobj=io.BytesIO(archive)) as tf:
        tf.extractall(tmp_path / "published", filter="data")
    root = tmp_path / "published/datasets/japanese"
    raw = (root / "manifest.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "8887ea59ac3e0b9de140dfead4ec7d964a58ca7353df872fc6771d199909ae52"
    )
    manifest = Manifest.model_validate_json(raw)
    assert digest(manifest.model_dump()) == (
        "681be5a7166e87dffb4fd917063849fab98362733d0859d380fc52e38b3e87da"
    )
    db = Store(tmp_path / "db")
    import_corpus(db, root)
    config = JapaneseConfig(
        corpus_key="ja-conversation@0.4.0", count=1000, seed=20261204, allow_unreviewed=True
    )
    frozen = build_japanese_set(db, config)
    assert frozen.set_hash == ("9b6df4b4fbac08dd4030f348b160022e3571f239347aec339e78d9d3e223144f")
    db.save_set(frozen)
    ensure_repository_corpora(db)
    assert db.get_set(frozen.set_id) == frozen
    assert build_japanese_set(db, config).set_hash == frozen.set_hash
    assert next(c for c in corpora(db) if c["key"] == config.corpus_key)["manifest_hash"] == (
        "681be5a7166e87dffb4fd917063849fab98362733d0859d380fc52e38b3e87da"
    )
