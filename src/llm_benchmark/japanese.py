"""Private corpus import, deterministic sampling and the public inference boundary."""

import hashlib
import random
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from llm_benchmark.domain import (
    AnswerSpec,
    FrozenSet,
    Problem,
    PublicProblem,
    SetConfig,
    canonical,
    digest,
)
from llm_benchmark.holdout import strict_json
from llm_benchmark.japanese_schema import RECORD, TARGETS, JapaneseConfig, Manifest
from llm_benchmark.storage import Store


def safe_file(root: Path, relative: str) -> Path:
    parts = PurePosixPath(relative)
    if (
        parts.is_absolute()
        or "\\" in relative
        or ":" in relative
        or any(p in {"..", "."} for p in relative.split("/"))
    ):
        raise ValueError("コーパス内の相対ファイルパスが不正です")
    current = root
    for part in parts.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("コーパス内のシンボリックリンクは使用できません")
    if not current.is_file() or not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("コーパスファイルがありません")
    return current


def import_corpus(store: Store, path: Path) -> dict:
    """One transaction, bounded line reads; never echo private validation inputs."""
    try:
        if path.is_symlink() or any(p.is_symlink() for p in path.parents):
            raise ValueError("symlink")
        manifest_path = path / "manifest.json" if path.is_dir() else path
        if manifest_path.is_symlink() or manifest_path.stat().st_size > 100000:
            raise ValueError("manifest limit")
        manifest = Manifest.model_validate(strict_json(manifest_path.read_text(encoding="utf-8")))
        root = manifest_path.parent
        key = manifest.corpus_id + "@" + manifest.version
        manifest_hash = digest(manifest.model_dump())
        report: dict = {
            "types": Counter(),
            "categories": Counter(),
            "difficulty_bands": Counter(),
            "validation": Counter(),
            "messages": Counter(),
            "lengths": Counter(),
            "correct_positions": Counter(),
            "near_duplicate_candidates": 0,
            "human_reviewed": 0,
            "semantic_quality": "未校正・人手確認実績のみ別記",
            "target_count": 10000,
        }
        seen_ids: set[str] = set()
        seen_input: set[str] = set()
        # Bounded fingerprint buckets flag near-duplicates, without claiming semantic verification.
        shingles: dict[str, set[str]] = defaultdict(set)
        sketches: dict[str, set[str]] = {}
        with store.connection() as con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute(
                "SELECT manifest_hash FROM japanese_corpora WHERE key=?", (key,)
            ).fetchone()
            if old and old[0] != manifest_hash:
                raise ValueError("immutable version")
            if not old:
                con.execute(
                    "INSERT INTO japanese_corpora VALUES(?,?,?,?)",
                    (key, manifest_hash, canonical(manifest.model_dump()), "{}"),
                )
            ordinal = 0
            for part in manifest.files:
                file = safe_file(root, part.path)
                if file.stat().st_size != part.bytes:
                    raise ValueError("byte size")
                hasher = hashlib.sha256()
                count = 0
                with file.open("rb") as stream:
                    while raw := stream.readline(1_000_001):
                        if len(raw) > 1_000_000 or not raw.strip():
                            raise ValueError("line limit")
                        hasher.update(raw)
                        record = RECORD.validate_python(
                            strict_json(raw.decode("utf-8")), strict=True
                        )
                        if record.schema_version != manifest.schema_version:
                            raise ValueError("record/manifest version mismatch")
                        if record.type != part.type:
                            raise ValueError("part type")
                        data = record.model_dump()
                        normalized = re.sub(
                            r"\s+", "", unicodedata.normalize("NFKC", canonical(data["input"]))
                        )
                        input_hash = digest(normalized)
                        if record.problem_id in seen_ids or input_hash in seen_input:
                            raise ValueError("duplicate ID/input")
                        seen_ids.add(record.problem_id)
                        seen_input.add(input_hash)
                        conversations = data["input"].get("cases", [data["input"]])
                        public_text = "\n".join(
                            [c.get("context", "") or "" for c in conversations]
                            + [m["content"] for c in conversations for m in c["messages"]]
                            + [o["content"] for o in data["input"].get("options", [])]
                        )
                        normalized_text = re.sub(
                            r"\s+", "", unicodedata.normalize("NFKC", public_text)
                        )
                        gram_hashes = {
                            digest(normalized_text[i : i + 5])[:16]
                            for i in range(max(0, len(normalized_text) - 4))
                        }
                        sketch = set(sorted(gram_hashes)[:64])
                        signatures = sorted(sketch)[:4]
                        candidates = (
                            set().union(*(shingles[s] for s in signatures)) if signatures else set()
                        )
                        if any(
                            len(sketch & sketches[c]) / max(1, len(sketch | sketches[c])) >= 0.7
                            for c in candidates
                        ):
                            report["near_duplicate_candidates"] += 1
                        sketches[record.problem_id] = sketch
                        for signature in signatures:
                            if len(shingles[signature]) < 100:
                                shingles[signature].add(record.problem_id)
                        report["types"][record.type] += 1
                        report["categories"][record.category_id] += 1
                        report["difficulty_bands"][
                            str(min(4, int(record.target_difficulty // 20)))
                        ] += 1
                        report["validation"][record.provenance.validation_status] += 1
                        report["human_reviewed"] += (
                            record.provenance.validation_status == "human_reviewed"
                        )
                        conversations = data["input"].get("cases", [data["input"]])
                        report["messages"][str(sum(len(c["messages"]) for c in conversations))] += 1
                        report["lengths"][str(len(normalized) // 100 * 100)] += 1
                        if record.type == "response_selection":
                            for i, option in enumerate(data["input"]["options"]):
                                if option["id"] in data["evaluation"]["correct_option_ids"]:
                                    report["correct_positions"][str(i)] += 1
                        if not old:
                            con.execute(
                                "INSERT INTO japanese_items VALUES(?,?,?,?,?,?,?,?,?)",
                                (
                                    key,
                                    ordinal,
                                    record.problem_id,
                                    record.type,
                                    record.category_id,
                                    record.target_difficulty,
                                    record.provenance.validation_status,
                                    digest(data),
                                    canonical(data),
                                ),
                            )
                        count += 1
                        ordinal += 1
                        if count > part.count:
                            raise ValueError("count exceeded")
                if count != part.count or hasher.hexdigest() != part.sha256:
                    raise ValueError("part integrity")
            if (
                manifest.validation_status == "human_reviewed"
                and report["human_reviewed"] != ordinal
            ):
                raise ValueError("review status")
            report["count"] = ordinal
            report["remaining_to_target"] = 10000 - ordinal
            report["near_duplicate_method"] = (
                "public-text character 5-gram bottom-64 sketch Jaccard >=0.7; bounded candidate lookup; semantic review required"
            )
            if not old:
                con.execute(
                    "UPDATE japanese_corpora SET report=? WHERE key=?", (canonical(report), key)
                )
        return {"key": key, "manifest_hash": manifest_hash, "report": report}
    except (ValueError, TypeError, OSError, RecursionError, OverflowError) as from_error:
        raise ValueError(
            "日本語コーパスの形式・パス・ハッシュ・重複・版・検証状態を確認してください（内容は非表示）"
        ) from from_error


def corpora(store: Store) -> list[dict]:
    import json

    with store.connection() as con:
        return [
            {
                "key": r[0],
                "manifest_hash": r[1],
                "manifest": json.loads(r[2]),
                "report": json.loads(r[3]),
            }
            for r in con.execute("SELECT * FROM japanese_corpora ORDER BY key")
        ]


def allocate(count: int, weights: dict) -> dict:
    total = sum(weights.values())
    exact = {k: count * v / total for k, v in weights.items()}
    result = {k: int(v) for k, v in exact.items()}
    for k in sorted(weights, key=lambda k: (-(exact[k] - result[k]), k))[
        : count - sum(result.values())
    ]:
        result[k] += 1
    return result


def build_japanese_set(store: Store, config: JapaneseConfig) -> FrozenSet:
    import json

    entries = {c["key"]: c for c in corpora(store)}
    if config.corpus_key not in entries:
        from llm_benchmark.japanese_repository import import_repository_corpus, repository_corpora

        if any(entry["key"] == config.corpus_key for entry in repository_corpora()):
            import_repository_corpus(store, config.corpus_key)
            entries = {c["key"]: c for c in corpora(store)}
        else:
            raise ValueError("指定したコーパスがありません")
    corpus = entries[config.corpus_key]
    if corpus["manifest"]["schema_version"] != "1.0.0":
        # Validate defaults before hashing so explicit defaults and saved config agree.
        # Legacy numeric representations remain untouched to preserve v1 freeze hashes.
        config = JapaneseConfig.model_validate(config.model_dump())
    with store.connection() as con:
        rows = con.execute(
            "SELECT data FROM japanese_items WHERE corpus_key=? ORDER BY ordinal",
            (config.corpus_key,),
        ).fetchall()
    candidates = [json.loads(r[0]) for r in rows]
    candidates = [
        r
        for r in candidates
        if r["type"] in config.types
        and (not config.categories or r["category_id"] in config.categories)
        and config.difficulty_min <= r["target_difficulty"] <= config.difficulty_max
        and (config.allow_unreviewed or r["provenance"]["validation_status"] == "human_reviewed")
    ]
    rng = random.Random(config.seed)
    quotas = allocate(config.count, {t: TARGETS[t] for t in sorted(config.types)})
    if config.count == len(candidates):
        quotas = {t: sum(r["type"] == t for r in candidates) for t in sorted(config.types)}
    if any(not any(r["type"] == t for r in candidates) for t in config.types):
        raise ValueError("指定形式に空の層があります")
    selected = []
    allocations = {}
    for kind, n in quotas.items():
        pool = [r for r in candidates if r["type"] == kind]
        if len(pool) < n:
            raise ValueError(
                f"形式 {kind} の対象問題が不足しています: 必要{n} / 利用可能{len(pool)}。形式・件数・人手確認条件を調整してください"
            )
        if config.categories and set(config.categories) - {r["category_id"] for r in pool}:
            raise ValueError("指定カテゴリに空の層があります。条件を調整してください")
        buckets: dict[tuple, list] = defaultdict(list)
        for r in pool:
            buckets[(r["category_id"], min(4, int(r["target_difficulty"] // 20)))].append(r)
        # Proportional to available strata, largest remainder; no cross-type replacement.
        slots = allocate(n, {k: len(v) for k, v in sorted(buckets.items())})
        allocations[kind] = {f"{k[0]}:{k[1]}": v for k, v in slots.items()}
        for bucket, take in slots.items():
            ordered = sorted(buckets[bucket], key=lambda r: r["problem_id"])
            rng.shuffle(ordered)
            selected.extend(ordered[:take])
    rng.shuffle(selected)
    problems = []
    logical = []
    for record in selected:
        r = strict_json(canonical(record))
        logical_hash = digest(r)
        logical.append(
            {
                "id": r["problem_id"],
                "type": r["type"],
                "category": r["category_id"],
                "band": min(4, int(r["target_difficulty"] // 20)),
                "hash": logical_hash,
            }
        )
        if r["schema_version"] == "1.2.0":
            logical[-1].update(
                knowledge_dependency=r["knowledge_dependency"],
                history_messages=len(r["input"]["messages"]) if r["type"] == "multi_turn" else None,
                tags=r["tags"],
            )
        if r["type"] == "response_selection":
            options = r["input"]["options"]
            rng.shuffle(options)
            r["display_mapping"] = {str(i + 1): o["id"] for i, o in enumerate(options)}
        cases = ["a", "b"] if r["type"] == "minimal_pair" else [None]
        for case in cases:
            problems.append(corpus_problem(r, case, config.seed, config.corpus_key))
    revision = {"1.0.0": 1, "1.1.0": 2, "1.2.0": 3}[corpus["manifest"]["schema_version"]]
    metadata = {
        "japanese": {
            "config": config.model_dump(),
            "corpus_hash": corpus["manifest_hash"],
            "logical_count": len(selected),
            "inference_count": len(problems),
            "items": logical,
            "strata": allocations,
            "rubric_version": corpus["manifest"]["rubric_version"],
            "purpose": "evaluation_only",
            "visibility": corpus["manifest"]["visibility"],
            "history_mode": "fixed",
            "grading_conditions": f"rule-v{revision}; human/local-judge separate immutable editions",
        }
    }
    if revision == 3:
        metadata["japanese"]["tag_registry_version"] = "1.0.0"
    internal = SetConfig(
        generator_ids=["japanese.corpus"],
        count=len(problems),
        seed=config.seed,
        fixed_ratio=1,
        profile=f"japanese-preview-v{revision}",
        evaluation_mode="japanese",
    )
    internal = SetConfig.model_validate(internal.model_dump())
    h = digest(
        {
            "config": internal.model_dump(),
            "metadata": metadata,
            "contents": [p.content_hash for p in problems],
        }
    )
    return FrozenSet(
        set_id="set-" + h[:24],
        set_hash=h,
        config=internal,
        problems=problems,
        profile_version=f"Japanese Preview v{revision}",
        grader_version=f"japanese-v{revision}",
        weights={p.problem_id: 1 / len(problems) for p in problems},
        metadata=metadata,
        warnings=[
            "日本語会話Preview: 評価・研究専用。学習用途は禁止。公開データは未知問題ではありません。",
            "ST/MTは品質評価、MP/RSは独立した正答率。既存能力点とは合算しません。",
            "難易度・部分点・採点器は未校正。人手未確認を含む場合も品質保証済みとは扱いません。",
            "固定履歴のassistant発言は対象モデルが生成した回答ではありません。",
            "エクスポートには私有コーパス・参照解答・回答が含まれます。公開しないでください。",
        ],
        duplicate_stats={"adopted": len(selected)},
        created_at=datetime.now(UTC).isoformat(),
    )


def corpus_problem(r: dict, case: str | None, seed: int, corpus_key: str) -> Problem:
    h = digest({"record": r, "case": case})
    return Problem(
        problem_id="p-" + h[:24],
        generator_id="japanese.corpus",
        category_id=r["category_id"],
        subcategory_id=r["subcategory_id"],
        tags=r["tags"],
        seed=seed,
        target_difficulty=r["target_difficulty"],
        prompt="日本語会話の公開入力",
        answer_spec=AnswerSpec(type="text", expected=None),
        grading_type="japanese." + r["type"],
        verification="experimental",
        origin="fixed",
        template=r["type"],
        representation="conversation",
        features={"japanese": r, "case_id": case, "logical_id": r["problem_id"]},
        provenance=corpus_key,
        content_hash=h,
    )


def public_problem(problem: Problem) -> PublicProblem:
    r = problem.features["japanese"]
    inp = r["input"]
    if r["type"] == "minimal_pair":
        inp = next(c for c in inp["cases"] if c["case_id"] == problem.features["case_id"])
    messages = [dict(m) for m in inp["messages"]]
    if inp.get("context"):
        messages[0]["content"] = "状況: " + inp["context"] + "\n\n" + messages[0]["content"]
    if r["type"] == "response_selection":
        messages[-1]["content"] += (
            "\n\n最も適切な返答を選び、番号だけで答えてください。\n"
            + "\n".join(f"{i + 1}: {o['content']}" for i, o in enumerate(inp["options"]))
        )
    return PublicProblem(
        problem_id=problem.problem_id,
        prompt="\n".join(m["role"] + ": " + m["content"] for m in messages),
        messages=messages,
    )
