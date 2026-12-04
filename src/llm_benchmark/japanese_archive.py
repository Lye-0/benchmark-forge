"""Exclusive, transactional restore of private Japanese forge-stream-v1 archives."""

import gzip
import json
import re
from pathlib import Path

from llm_benchmark.domain import FrozenSet, ModelConfig, Problem, Result, canonical, digest
from llm_benchmark.holdout import strict_json
from llm_benchmark.japanese import corpus_problem
from llm_benchmark.japanese_schema import RECORD
from llm_benchmark.storage import Store


def restore_japanese_archive(store: Store, path: Path) -> dict:
    try:
        if path.is_symlink() or path.stat().st_size > 2_000_000_000:
            raise ValueError("archive size/path")
        with (
            gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb") as stream,
            store.connection() as con,
        ):
            con.execute("BEGIN IMMEDIATE")
            header = strict_json(stream.readline(20_000_001).decode("utf-8"))
            if header.get("type") != "run" or header.get("export_schema") != "forge-stream-v1":
                raise ValueError("format")
            frozen = FrozenSet.model_validate({**header["frozen_set_header"], "problems": []})
            combined = (
                "combined" in frozen.metadata
                and frozen.config.evaluation_mode == "text"
                and frozen.grader_version == "1.0.0"
            )
            if not combined:
                if frozen.config.evaluation_mode != "japanese" or frozen.grader_version not in {
                    "japanese-v1",
                    "japanese-v2",
                    "japanese-v3",
                }:
                    raise ValueError("mode")
            run_id = header["id"]
            if (
                not re.fullmatch(r"run-[0-9a-f]{24}", run_id)
                or header["set_id"] != frozen.set_id
                or header["set_hash"] != frozen.set_hash
            ):
                raise ValueError("identity")
            if header["status"] not in {
                "queued",
                "running",
                "pausing",
                "paused",
                "completed",
                "cancelled",
            }:
                raise ValueError("run status")
            if con.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone():
                raise ValueError("restore never overwrites existing runs")
            existing = con.execute("SELECT data FROM sets WHERE id=?", (frozen.set_id,)).fetchone()
            if existing and json.loads(existing[0]) != frozen.model_dump(exclude={"problems"}):
                raise ValueError("set conflict")
            if not existing:
                con.execute(
                    "INSERT INTO sets VALUES(?,?)",
                    (frozen.set_id, frozen.model_dump_json(exclude={"problems"})),
                )
            model = ModelConfig.model_validate(header["model"])
            # Active work must be explicitly resumed after restoring on a different process.
            status = (
                "paused"
                if header["status"] in {"queued", "running", "pausing"}
                else header["status"]
            )
            con.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?,?,?,?)",
                (
                    run_id,
                    frozen.set_id,
                    model.model_dump_json(),
                    status,
                    header["created_at"],
                    header["updated_at"],
                    header["revision"],
                    canonical(header["environment"]),
                ),
            )
            ids: dict[int, str] = {}
            hashes = []
            restored_problems = []
            result_indices: set[int] = set()
            byte_count = 0
            records = 0
            for raw in iter(lambda: stream.readline(20_000_001), b""):
                byte_count += len(raw)
                if len(raw) > 20_000_000 or byte_count > 2_000_000_000:
                    raise ValueError("expanded limit")
                record = strict_json(raw.decode("utf-8"))
                kind = record.pop("type")
                if kind == "problem":
                    index = record.pop("index")
                    problem = Problem.model_validate(record)
                    if (
                        type(index) is not int
                        or index != len(ids)
                        or index >= 11500
                        or (not combined and not problem.grading_type.startswith("japanese."))
                    ):
                        raise ValueError("case order")
                    if problem.grading_type.startswith("japanese."):
                        corpus_record = problem.features["japanese"]
                        RECORD.validate_python(
                            {k: v for k, v in corpus_record.items() if k != "display_mapping"},
                            strict=True,
                        )
                        expected_version = (
                            frozen.metadata["japanese"]["rubric_version"]
                            if combined
                            else {
                                "japanese-v1": "1.0.0",
                                "japanese-v2": "1.1.0",
                                "japanese-v3": "1.2.0",
                            }[frozen.grader_version]
                        )
                        if (
                            corpus_record["schema_version"] != expected_version
                            or frozen.metadata["japanese"]["rubric_version"] != expected_version
                        ):
                            raise ValueError("archive schema/rubric version mismatch")
                        if (
                            digest({"record": corpus_record, "case": problem.features["case_id"]})
                            != problem.content_hash
                            or problem.problem_id != "p-" + problem.content_hash[:24]
                        ):
                            raise ValueError("case integrity")
                        expected_problem = corpus_problem(
                            corpus_record,
                            problem.features["case_id"],
                            frozen.config.seed,
                            frozen.metadata["japanese"]["config"]["corpus_key"],
                        )
                        if combined:
                            expected_problem = expected_problem.model_copy(
                                update={
                                    "generator_id": "japanese." + corpus_record["type"],
                                    "category_id": "17",
                                }
                            )
                        if expected_problem != problem:
                            raise ValueError("derived case metadata integrity")
                    elif not combined or problem.generator_id not in frozen.config.generator_ids:
                        raise ValueError("unexpected ordinary problem")
                    restored_problems.append(problem)
                    ids[index] = problem.problem_id
                    hashes.append(problem.content_hash)
                    if not existing:
                        con.execute(
                            "INSERT INTO set_items VALUES(?,?,?)",
                            (frozen.set_id, index, problem.model_dump_json()),
                        )
                    else:
                        old = con.execute(
                            "SELECT data FROM set_items WHERE set_id=? AND idx=?",
                            (frozen.set_id, index),
                        ).fetchone()
                        if old is None or json.loads(old[0]) != problem.model_dump():
                            raise ValueError("case conflict")
                elif kind == "result":
                    record.pop("problem", None)
                    result = Result.model_validate(record)
                    if ids.get(result.index) != result.problem_id or result.index in result_indices:
                        raise ValueError("result mapping")
                    result_indices.add(result.index)
                    con.execute(
                        "INSERT INTO results VALUES(?,?,?)",
                        (run_id, result.index, result.model_dump_json()),
                    )
                elif kind == "attempt":
                    if record["run_id"] != run_id or record["idx"] not in ids:
                        raise ValueError("attempt mapping")
                    con.execute(
                        "INSERT INTO attempts(run_id,idx,ordinal,status,started_at,finished_at,data) VALUES(?,?,?,?,?,?,?)",
                        (
                            run_id,
                            record["idx"],
                            record["ordinal"],
                            record["status"],
                            record["started_at"],
                            record["finished_at"],
                            canonical(record["data"]) if record["data"] is not None else None,
                        ),
                    )
                elif kind == "japanese_judgment":
                    if (
                        record["run_id"] != run_id
                        or record["idx"] not in result_indices
                        or record["data"]["status"] != record["status"]
                    ):
                        raise ValueError("judgment mapping")
                    con.execute(
                        "INSERT INTO japanese_judgments(run_id,idx,edition,status,data,created_at) VALUES(?,?,?,?,?,?)",
                        (
                            run_id,
                            record["idx"],
                            record["edition"],
                            record["status"],
                            canonical(record["data"]),
                            record["created_at"],
                        ),
                    )
                else:
                    raise ValueError("unknown record type")
                records += 1
            if combined:
                from llm_benchmark.combined import combined_digest

                expected = combined_digest(
                    frozen.config, restored_problems, frozen.metadata, frozen.weights
                )
            else:
                expected = digest(
                    {
                        "config": frozen.config.model_dump(),
                        "metadata": frozen.metadata,
                        "contents": hashes,
                    }
                )
            if (
                expected != frozen.set_hash
                or frozen.set_id != "set-" + expected[:24]
                or len(ids) != (len(frozen.weights) if combined else frozen.config.count)
                or len(ids) != len(frozen.weights)
                or set(ids.values()) != set(frozen.weights)
            ):
                raise ValueError("frozen integrity")
        return {
            "run_id": run_id,
            "set_id": frozen.set_id,
            "inference_cases": len(ids),
            "results": len(result_indices),
            "records": records,
            "status": status,
        }
    except (
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OSError,
        RecursionError,
        OverflowError,
    ) as exc:
        raise ValueError(
            "日本語アーカイブの形式・整合性・既存データとの競合を確認してください（内容は非表示）"
        ) from exc
