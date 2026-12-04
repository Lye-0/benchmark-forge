"""Public corpus exception must never allow local results or credentials."""

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_japanese import artificial, write_corpus

ROOT = Path(__file__).resolve().parents[1]


def repository(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/secret_scan.py", tmp_path / "scripts/secret_scan.py")
    r = artificial("single_turn")
    r["provenance"].update(source_type="ai_generated", source_model="synthetic test identity")
    data = write_corpus(tmp_path / "datasets/japanese/release", [r])
    raw = (data / "manifest.json").read_bytes()
    catalog = {
        "format": "forge-japanese-repository-v1",
        "purpose": "evaluation_only",
        "datasets": [
            {
                "key": "artificial@test",
                "manifest": "release/manifest.json",
                "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            }
        ],
    }
    (data.parent / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    return tmp_path


def scan(root):
    return subprocess.run(
        [sys.executable, str(root / "scripts/secret_scan.py")],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def test_registered_real_format_is_allowed_but_modified_part_is_not(tmp_path):
    root = repository(tmp_path)
    assert scan(root).returncode == 0
    p = root / "datasets/japanese/release/single_turn.jsonl"
    p.write_bytes(p.read_bytes() + b" ")
    assert scan(root).returncode == 1


@pytest.mark.parametrize(
    "name,content",
    [
        ("results/run.jsonl", '{"type":"run","id":"run-synthetic"}'),
        (
            "datasets/japanese/quality/hidden.json",
            '{"wrapped":[{"run_id":"run-synthetic","answer":"private"}]}',
        ),
        (
            "datasets/japanese/quality/scores.json",
            '{"answer_hash":"synthetic","axis_scores":{"naturalness":4}}',
        ),
        ("datasets/japanese/quality/contact.json", '{"contact":"person@real-mail.tld"}'),
        ("datasets/japanese/quality/phone.json", '{"contact":"090-1234-5678"}'),
        ("weights.pth", "model"),
        ("database.sqlite-wal", "database"),
        (".env.local", "EXAMPLE=value"),
        ("credentials.json", "{}"),
        ("datasets/japanese/quality/key.json", json.dumps({"value": "sk-" + "x" * 40})),
    ],
)
def test_local_artifacts_rejected_even_inside_dataset_tree(tmp_path, name, content):
    root = repository(tmp_path)
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    r = scan(root)
    assert r.returncode == 1
    assert "private" not in r.stderr
    assert "sk-" + "x" * 40 not in r.stderr


def test_uncataloged_corpus_is_not_an_exception(tmp_path):
    root = repository(tmp_path)
    shutil.copy(root / "datasets/japanese/release/single_turn.jsonl", root / "unapproved.jsonl")
    assert scan(root).returncode == 1
