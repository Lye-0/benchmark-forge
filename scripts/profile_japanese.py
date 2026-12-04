"""Artificial lifecycle load test; never a natural Japanese corpus or model score.

Requires dev dependencies. Outputs aggregates only; private intermediate data lives
in a temporary subdirectory of .benchmark-forge and is removed after validation.
"""

import json
import runpy
import tempfile
import time
from pathlib import Path

from llm_benchmark.domain import Result, canonical
from llm_benchmark.japanese import build_japanese_set, import_corpus
from llm_benchmark.japanese_archive import restore_japanese_archive
from llm_benchmark.japanese_grading import japanese_summary, rule_grade
from llm_benchmark.japanese_schema import JapaneseConfig
from llm_benchmark.storage import Store


def main():
    root = Path(__file__).resolve().parents[1]
    helpers = runpy.run_path(str(root / "tests" / "test_japanese.py"))
    artificial, write_corpus = helpers["artificial"], helpers["write_corpus"]
    private = root / ".benchmark-forge"
    private.mkdir(exist_ok=True)
    report = {
        "kind": "artificial-software-load-only",
        "natural_corpus_items": 0,
        "real_model_inferences": 0,
        "runs": [],
    }
    for counts in [(400, 300, 150, 150), (4000, 3000, 1500, 1500)]:
        with tempfile.TemporaryDirectory(prefix="japanese-load-", dir=private) as temporary:
            path = Path(temporary)
            rows = []
            started = time.perf_counter()
            for kind, n in zip(helpers["KINDS"], counts, strict=True):
                for i in range(n):
                    row = artificial(kind, i)
                    # A long, fixed MT history tests storage/transport sizes, not linguistic diversity.
                    if kind == "multi_turn":
                        row["input"]["messages"][1]["content"] += "人工負荷試験用の固定履歴。" * 160
                    rows.append(row)
            write_corpus(path / "corpus", rows, version="load")
            db = Store(path / "db")
            stage = time.perf_counter()
            imported = import_corpus(db, path / "corpus")
            import_seconds = time.perf_counter() - stage
            stage = time.perf_counter()
            frozen = build_japanese_set(
                db,
                JapaneseConfig(
                    corpus_key="artificial@load", count=sum(counts), allow_unreviewed=True
                ),
            )
            db.save_set(frozen)
            freeze_seconds = time.perf_counter() - stage
            assert len(frozen.problems) == sum(counts) + counts[2]
            run = db.create_run(frozen.set_id, db.get_model("mock-reference"))
            stage = time.perf_counter()
            for i, p in enumerate(frozen.problems):
                answer = "1" if p.grading_type == "japanese.response_selection" else "accept"
                value = rule_grade(p, answer)
                db.save_result(
                    run,
                    Result(
                        index=i,
                        problem_id=p.problem_id,
                        status=("correct" if value["correct"] else "incorrect")
                        if value["status"] == "scored"
                        else "ungradable",
                        correct=value["correct"] is True,
                        answer=answer,
                        reason="人工診断のみ",
                        latency_seconds=0,
                        metrics={"japanese_grade": value},
                    ),
                )
            db.status(run, "completed")
            save_seconds = time.perf_counter() - stage
            stage = time.perf_counter()
            summary = japanese_summary(db, run)
            for offset in range(0, len(frozen.problems), 100):
                assert len(db.result_page(run, offset=offset, limit=100)["results"]) == min(
                    100, len(frozen.problems) - offset
                )
            archive = path / "private.jsonl"
            with archive.open("w", encoding="utf-8") as file:
                for record in db.iter_export(run):
                    file.write(canonical(record) + "\n")
            restored = Store(path / "restored")
            restoration = restore_japanese_archive(restored, archive)
            assert restoration["inference_cases"] == len(frozen.problems)
            assert restored.set_header(frozen.set_id)["set_hash"] == frozen.set_hash
            assert japanese_summary(restored, run) == summary
            report["runs"].append(
                {
                    "logical_count": sum(counts),
                    "types": dict(zip(helpers["KINDS"], counts, strict=True)),
                    "inference_cases": len(frozen.problems),
                    "record_validation_count": imported["report"]["count"],
                    "fixed_mt_characters": len(rows[counts[0]]["input"]["messages"][1]["content"]),
                    "import_seconds": round(import_seconds, 3),
                    "freeze_save_seconds": round(freeze_seconds, 3),
                    "artificial_result_save_seconds": round(save_seconds, 3),
                    "page_export_restore_seconds": round(time.perf_counter() - stage, 3),
                    "total_seconds": round(time.perf_counter() - started, 3),
                    "archive_bytes": archive.stat().st_size,
                    "database_bytes": db.path.stat().st_size,
                    "restored_results": restoration["results"],
                    "passed": True,
                }
            )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
