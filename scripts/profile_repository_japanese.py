"""Verify the actual bundled corpus lifecycle, optionally executing Mock only.

Requires dev dependencies. Intermediate DBs, answers and archives stay in a
private temporary directory and are removed. Stdout contains aggregate evidence.
This is software verification, not a target-model or Judge evaluation.
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from llm_benchmark.api import create_app
from llm_benchmark.cli import app
from llm_benchmark.combined import JAPANESE_ITEMS
from llm_benchmark.domain import SetConfig, canonical
from llm_benchmark.japanese import build_japanese_set
from llm_benchmark.japanese_archive import restore_japanese_archive
from llm_benchmark.japanese_repository import (
    dataset_root,
    ensure_repository_corpora,
    repository_corpora,
)
from llm_benchmark.japanese_schema import JapaneseConfig, Manifest
from llm_benchmark.runner import Scheduler, summarize
from llm_benchmark.sets import build_set
from llm_benchmark.storage import Store


def profile(expected: int, mock: bool) -> dict:
    entries = repository_corpora()
    if len(entries) != 1 or entries[0]["count"] != expected:
        raise ValueError("Expected count must match the actual repository corpus")
    key = entries[0]["key"]
    manifest = Manifest.model_validate_json((dataset_root() / "manifest.json").read_bytes())
    expected_cases = expected + sum(p.count for p in manifest.files if p.type == "minimal_pair")
    report = {
        "kind": "actual-repository-corpus-software-verification",
        "corpus": entries[0],
        "real_model_inferences": 0,
        "judge_calls": 0,
        "human_reviewed": 0,
        "timings_seconds": {},
    }
    started = time.perf_counter()

    def measured(name, operation):
        stage = time.perf_counter()
        result = operation()
        report["timings_seconds"][name] = round(time.perf_counter() - stage, 3)
        print(f"{name}: {report['timings_seconds'][name]}s", file=sys.stderr, flush=True)
        return result

    private = dataset_root().parents[1] / ".benchmark-forge"
    private.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="repository-load-", dir=private) as temporary:
        path = Path(temporary)
        db = Store(path / "source")
        measured("automatic_import", lambda: ensure_repository_corpora(db))
        measured("reuse_and_hash_verification", lambda: ensure_repository_corpora(db))
        config = SetConfig(generator_ids=list(JAPANESE_ITEMS), count=expected, seed=20261205)
        frozen = measured("shared_freeze", lambda: build_set(config, db))
        assert frozen.metadata["combined"]["logical_count"] == expected
        assert build_set(config, db).set_hash == frozen.set_hash
        measured("sqlite_save", lambda: db.save_set(frozen))
        assert db.get_set(frozen.set_id) == frozen
        legacy = measured(
            "legacy_freeze",
            lambda: build_japanese_set(
                db, JapaneseConfig(corpus_key=key, count=expected, allow_unreviewed=True)
            ),
        )
        inference_cases = len(frozen.problems)
        assert inference_cases == expected_cases
        assert len({p.problem_id for p in frozen.problems}) == expected_cases
        assert len(legacy.problems) == inference_cases
        del legacy
        filters = [
            {"types": ["single_turn"], "categories": ["daily_conversation"]},
            {"types": ["single_turn"], "difficulty_min": 80},
            {"types": ["minimal_pair"]},
            {"types": ["response_selection"]},
        ]
        for selection in filters:
            build_japanese_set(
                db, JapaneseConfig(corpus_key=key, count=1, allow_unreviewed=True, **selection)
            )
        previous = os.environ.get("FORGE_DATA_DIR")
        try:
            os.environ["FORGE_DATA_DIR"] = str(path / "fresh-cli")
            response = measured(
                "fresh_cli",
                lambda: CliRunner().invoke(
                    app,
                    [
                        "generate",
                        "--count",
                        str(expected),
                        "--generators",
                        ",".join(JAPANESE_ITEMS),
                    ],
                ),
            )
            assert response.exit_code == 0, response.output
            assert json.loads(response.stdout)["count"] == inference_cases
        finally:
            if previous is None:
                os.environ.pop("FORGE_DATA_DIR", None)
            else:
                os.environ["FORGE_DATA_DIR"] = previous
        with TestClient(create_app(path / "fresh-api"), base_url="http://127.0.0.1") as client:
            response = measured(
                "fresh_api", lambda: client.post("/api/sets", json=config.model_dump())
            )
            assert response.status_code == 200, response.text
            assert response.json()["logical_count"] == expected
            assert response.json()["count"] == inference_cases
            detail = client.get(f"/api/sets/{response.json()['set_id']}")
            assert detail.status_code == 200, detail.text
            assert len(detail.json()["problems"]) == inference_cases
        run = db.create_run(frozen.set_id, db.get_model("mock-reference"))
        if mock:
            measured("mock_execution", lambda: asyncio.run(Scheduler(db).execute(run)))
            summary = measured("aggregation", lambda: summarize(db, run))
            assert summary["completed"] == inference_cases
            assert db.run_status(run) == "completed"
            report["mock_scoring_states"] = summary["japanese"]["scoring_states"]
        assert sum(1 for _ in db.iter_problems(frozen.set_id)) == inference_cases
        if mock:
            for offset in range(0, inference_cases, 100):
                assert len(db.result_page(run, offset=offset, limit=100)["results"]) == min(
                    100, inference_cases - offset
                )
        archive = path / "private-archive.jsonl"
        with archive.open("w", encoding="utf-8", newline="\n") as stream:
            for row in db.iter_export(run):
                stream.write(canonical(row) + "\n")
        restored = Store(path / "restored")
        outcome = measured("restore", lambda: restore_japanese_archive(restored, archive))
        assert outcome["inference_cases"] == inference_cases
        assert restored.get_set(frozen.set_id) == frozen
        if mock:
            assert restored.run(run)["results"] == db.run(run)["results"]
            assert summarize(restored, run) == summary
        report.update(
            logical_count=expected,
            inference_cases=inference_cases,
            mock_inferences=inference_cases if mock else 0,
            set_hash=frozen.set_hash,
            filters=filters,
            archive_bytes=archive.stat().st_size,
            database_bytes=db.path.stat().st_size,
            private_artifacts_retained=False,
            passed=True,
        )
    report["total_seconds"] = round(time.perf_counter() - started, 3)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected", type=int, required=True)
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()
    print(json.dumps(profile(args.expected, args.mock), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
