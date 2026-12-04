"""Select fixed Japanese records alongside ordinary benchmark generators."""

import random
from collections import Counter
from datetime import UTC, datetime

from llm_benchmark.domain import FrozenSet, Problem, SetConfig, digest
from llm_benchmark.generators import REGISTRY
from llm_benchmark.japanese import build_japanese_set
from llm_benchmark.japanese_repository import ensure_repository_corpora, repository_corpora
from llm_benchmark.japanese_schema import JapaneseConfig
from llm_benchmark.storage import Store

JAPANESE_ITEMS = {
    "japanese.single_turn": "単発会話の自然さ・意図理解",
    "japanese.multi_turn": "複数ターンの文脈理解",
    "japanese.minimal_pair": "表現の違いと意味の理解",
    "japanese.response_selection": "文脈に合う返答の選択",
}


def japanese_category() -> dict:
    entries = repository_corpora()
    return {
        "id": "17",
        "name": "日本語能力",
        "status": "fixed",
        "subcategories": [
            {
                "id": "日本語会話",
                "name": "日本語会話",
                "generators": [
                    {
                        "id": key,
                        "category_id": "17",
                        "subcategory_id": "日本語会話",
                        "name": name,
                        "status": "fixed",
                        "version": entries[0]["key"].split("@")[1],
                        "template": key,
                        "answer_type": "conversation",
                        "difficulty_range": [0, 100],
                    }
                    for key, name in JAPANESE_ITEMS.items()
                ]
                if entries
                else [],
            }
        ],
    }


def build_combined_set(config: SetConfig, store: Store) -> FrozenSet:
    from llm_benchmark.sets import SetUnavailable, build_set

    config = SetConfig.model_validate(config.model_dump())

    unknown = set(config.generator_ids) - REGISTRY.keys() - JAPANESE_ITEMS.keys()
    if unknown or config.evaluation_mode != "text" or config.profile.lower().startswith("standard"):
        raise SetUnavailable("通常評価の対応済み項目とPreviewを選択してください")
    ensure_repository_corpora(store)
    releases = repository_corpora()
    if not releases:
        raise SetUnavailable("同梱の日本語データセットがありません")
    selected = sorted(config.generator_ids)
    categories = {
        key: "17" if key in JAPANESE_ITEMS else REGISTRY[key].category_id for key in selected
    }
    quotas = Counter({key: 1 for key in selected})
    category_counts = Counter(categories.values())
    with store.connection() as con:
        available = dict(
            con.execute(
                "SELECT type,count(*) FROM japanese_items WHERE corpus_key=? AND difficulty BETWEEN ? AND ? GROUP BY type",
                (releases[0]["key"], config.difficulty_min, config.difficulty_max),
            )
        )
    capacities = {
        key: available.get(key.split(".")[1], 0) if key in JAPANESE_ITEMS else config.count
        for key in selected
    }
    if any(capacities[key] < 1 for key in selected):
        raise SetUnavailable("指定した難易度に問題がない項目があります")
    for _ in range(config.count - len(selected)):
        options = [key for key in selected if quotas[key] < capacities[key]]
        if not options:
            raise SetUnavailable(
                "選択した固定データの件数が不足しています。問題数・範囲を調整してください"
            )
        category = min({categories[key] for key in options}, key=lambda c: (category_counts[c], c))
        key = min(
            (key for key in options if categories[key] == category), key=lambda k: (quotas[k], k)
        )
        quotas[key] += 1
        category_counts[category] += 1
    if config.count + quotas.get("japanese.minimal_pair", 0) > 11500:
        raise SetUnavailable("日本語を含むセットの推論回数の上限は11500回です")
    ordinary = [key for key in selected if key not in JAPANESE_ITEMS]
    if sum(quotas[key] for key in ordinary) > 8000:
        raise SetUnavailable("通常生成器への割り当ての上限は8000問です")
    problems = []
    warnings = []
    ordinary_set = None
    if ordinary:
        ordinary_set = build_set(
            config.model_copy(
                update={"generator_ids": ordinary, "count": sum(quotas[k] for k in ordinary)}
            )
        )
        problems.extend(ordinary_set.problems)
        warnings.extend(ordinary_set.warnings)
    japanese_meta = None
    for key in selected:
        if key not in JAPANESE_ITEMS:
            continue
        kind = key.split(".")[1]
        subset = build_japanese_set(
            store,
            JapaneseConfig(
                corpus_key=releases[0]["key"],
                count=quotas[key],
                seed=config.seed,
                difficulty_min=config.difficulty_min,
                difficulty_max=config.difficulty_max,
                types=[kind],
                allow_unreviewed=True,
            ),
        )
        for problem in subset.problems:
            # Keep source category in the immutable record and scoring metadata.
            problems.append(problem.model_copy(update={"generator_id": key, "category_id": "17"}))
        meta = subset.metadata["japanese"]
        if japanese_meta is None:
            japanese_meta = {
                **meta,
                "items": [],
                "strata": {},
                "logical_count": 0,
                "inference_count": 0,
            }
        japanese_meta["items"].extend(meta["items"])
        japanese_meta["strata"].update(meta["strata"])
        japanese_meta["logical_count"] += meta["logical_count"]
        japanese_meta["inference_count"] += meta["inference_count"]
        warnings.extend(subset.warnings)
    assert japanese_meta is not None
    japanese_meta["config"] = {
        **japanese_meta["config"],
        "types": [key.split(".")[1] for key in selected if key in JAPANESE_ITEMS],
        "count": japanese_meta["logical_count"],
    }
    metadata = {
        "japanese": japanese_meta,
        "combined": {
            "version": "1",
            "logical_count": config.count,
            "ordinary_count": len(ordinary_set.problems) if ordinary_set else 0,
            "allocations": dict(quotas),
        },
    }
    problems = [Problem.model_validate(p.model_dump()) for p in problems]
    random.Random(config.seed).shuffle(problems)
    weights = {
        p.problem_id: ordinary_set.weights[p.problem_id]
        if ordinary_set and not p.grading_type.startswith("japanese.")
        else 0.0
        for p in problems
    }
    h = combined_digest(config, problems, metadata, weights)
    return FrozenSet(
        set_id="set-" + h[:24],
        set_hash=h,
        config=config,
        problems=problems,
        profile_version="Combined Preview v1",
        grader_version="1.0.0",
        weights=weights,
        metadata=metadata,
        warnings=list(dict.fromkeys(warnings)),
        duplicate_stats={
            "adopted": config.count,
            "structures": len({p.template for p in problems}),
        },
        created_at=datetime.now(UTC).isoformat(),
    )


def combined_digest(config: SetConfig, problems: list, metadata: dict, weights: dict) -> str:
    return digest(
        {
            "config": config.model_dump(),
            "problems": [p.model_dump() for p in problems],
            "metadata": metadata,
            "version": "combined-v1",
            "weights": weights,
        }
    )
