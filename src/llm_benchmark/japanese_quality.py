"""Descriptive, local-only corpus checks; never a linguistic adoption decision."""

import json
import re
import statistics
import unicodedata
from collections import Counter, defaultdict

from llm_benchmark.domain import canonical, digest
from llm_benchmark.japanese_schema import CORE_AXES
from llm_benchmark.japanese_tags import TAG_REGISTRY_VERSION
from llm_benchmark.storage import Store


def corpus_quality(store: Store, corpus_key: str) -> dict:
    counters: dict[str, Counter] = defaultdict(Counter)
    difficulties: dict[str, list[float]] = defaultdict(list)
    references: dict[str, Counter] = defaultdict(Counter)
    axes: dict[str, Counter] = defaultdict(Counter)
    lengths: dict[str, list[int]] = defaultdict(list)
    full_credit_lengths: list[int] = []
    other_lengths: list[int] = []
    seen: dict[str, str] = {}
    duplicates = []
    missing_mandatory = []
    shortest = longest = multi_correct = 0
    random_baselines: dict[str, list[tuple[float, float]]] = defaultdict(list)
    length_baselines: dict[str, dict[str, list[tuple[float, float]]]] = {
        "longest": defaultdict(list),
        "shortest": defaultdict(list),
    }
    with store.connection() as con:
        header = con.execute(
            "SELECT manifest_hash,manifest,report FROM japanese_corpora WHERE key=?", (corpus_key,)
        ).fetchone()
        if header is None:
            raise ValueError("先にコーパスを取り込んでください")
        for row in con.execute(
            "SELECT data FROM japanese_items WHERE corpus_key=? ORDER BY ordinal", (corpus_key,)
        ):
            record = json.loads(row[0])
            kind = record["type"]
            e = record["evaluation"]
            counters["types"][kind] += 1
            counters["categories"][record["category_id"]] += 1
            counters["categories_by_type:" + kind][record["category_id"]] += 1
            counters["tags_by_type:" + kind].update(record["tags"])
            counters["validation_status"][record["provenance"]["validation_status"]] += 1
            counters["tags"].update(record["tags"])
            counters["schema_versions"][record["schema_version"]] += 1
            counters["knowledge_dependency"][
                record.get("knowledge_dependency", "unclassified_legacy")
            ] += 1
            counters["knowledge_by_type:" + kind][
                record.get("knowledge_dependency", "unclassified_legacy")
            ] += 1
            difficulties[kind].append(record["target_difficulty"])
            counters["difficulty_bands"][str(min(4, int(record["target_difficulty"] // 20)))] += 1
            counters["difficulty_bands_by_type:" + kind][
                str(min(4, int(record["target_difficulty"] // 20)))
            ] += 1
            normalized = re.sub(
                r"\s+", "", unicodedata.normalize("NFKC", canonical(record["input"]))
            )
            fingerprint = digest(normalized)
            if fingerprint in seen:
                duplicates.append([seen[fingerprint], record["problem_id"]])
            seen[fingerprint] = record["problem_id"]
            if kind in {"single_turn", "multi_turn"}:
                references[kind][str(len(e["reference_answers"]))] += 1
                axes[kind].update(e["axes"])
                mandatory = CORE_AXES | ({"context"} if kind == "multi_turn" else set())
                if not mandatory <= set(e["axes"]):
                    missing_mandatory.append(record["problem_id"])
                else:
                    counters["mandatory_axes_complete"][kind] += 1
                counters["axis_counts"][str(len(e["axes"]))] += 1
                lengths[kind].append(sum(len(m["content"]) for m in record["input"]["messages"]))
            if kind == "multi_turn":
                n = len(record["input"]["messages"])
                counters["multi_turn_messages"][str(n)] += 1
                bucket = (
                    "3"
                    if n == 3
                    else "5-7"
                    if n <= 7
                    else "9-15"
                    if n <= 15
                    else "17-31"
                    if n <= 31
                    else "33+"
                )
                counters["multi_turn_buckets"][bucket] += 1
                counters["context_requirement_modes"].update(
                    r["requirement"] for r in e["context_requirements"]
                )
            if kind == "minimal_pair":
                counters["pair_relations"][e["contrast"]["expected_relation"]] += 1
                counters["pair_history_structure"][
                    "role_history"
                    if all(len(c["messages"]) > 1 for c in record["input"]["cases"])
                    else "single_message"
                ] += 1
                counters["pair_changed_features"][e["contrast"]["changed_feature"]] += 1
            if kind == "response_selection":
                options = record["input"]["options"]
                option_lengths = [len(o["content"]) for o in options]
                full = set(e["correct_option_ids"])
                chance = (
                    len(full) / len(options),
                    sum(e["option_scores"][o["id"]] for o in options) / len(options),
                )
                random_baselines["all"].append(chance)
                random_baselines[str(min(4, int(record["target_difficulty"] // 20)))].append(chance)
                band = str(min(4, int(record["target_difficulty"] // 20)))
                for name, extreme in [
                    ("longest", max(option_lengths)),
                    ("shortest", min(option_lengths)),
                ]:
                    selected = [o for o in options if len(o["content"]) == extreme]
                    heuristic = (
                        sum(o["id"] in full for o in selected) / len(selected),
                        sum(e["option_scores"][o["id"]] for o in selected) / len(selected),
                    )
                    length_baselines[name]["all"].append(heuristic)
                    length_baselines[name][band].append(heuristic)
                multi_correct += len(full) > 1
                counters["full_credit_option_counts"][str(len(full))] += 1
                counters["full_credit_ids"].update(full)
                for index, option in enumerate(options):
                    score = e["option_scores"][option["id"]]
                    counters["option_scores"][str(score)] += 1
                    if option["id"] in full:
                        counters["full_credit_positions"][str(index + 1)] += 1
                        full_credit_lengths.append(len(option["content"]))
                    else:
                        other_lengths.append(len(option["content"]))
                shortest += any(
                    len(o["content"]) == min(option_lengths) for o in options if o["id"] in full
                )
                longest += any(
                    len(o["content"]) == max(option_lengths) for o in options if o["id"] in full
                )

    def numeric_summary(values):
        return (
            {
                "min": min(values),
                "median": statistics.median(values),
                "max": max(values),
                "distinct_values": len(set(values)),
                "values": dict(Counter(str(v) for v in sorted(values))),
            }
            if values
            else None
        )

    imported = json.loads(header[2])
    return {
        "format": "forge-japanese-quality-v1",
        "purpose": "evaluation_only",
        "visibility": json.loads(header[1])["visibility"],
        "corpus_key": corpus_key,
        "manifest_hash": header[0],
        "count": sum(counters["types"].values()),
        "tag_registry_version": TAG_REGISTRY_VERSION
        if counters["schema_versions"].get("1.2.0")
        else None,
        "missing_mandatory_axes": missing_mandatory,
        "distributions": {
            key: dict(sorted(value.items())) for key, value in sorted(counters.items())
        },
        "difficulty": {
            kind: numeric_summary(values) for kind, values in sorted(difficulties.items())
        },
        "reference_answer_counts": {kind: dict(value) for kind, value in references.items()},
        "selected_axes": {kind: dict(value) for kind, value in axes.items()},
        "conversation_characters": {
            kind: numeric_summary(values) for kind, values in lengths.items()
        },
        "response_selection": {
            "intentional_multiple_correct": multi_correct,
            "mean_full_credit_length": statistics.mean(full_credit_lengths)
            if full_credit_lengths
            else None,
            "mean_other_length": statistics.mean(other_lengths) if other_lengths else None,
            "full_credit_is_shortest_items": shortest,
            "full_credit_is_longest_items": longest,
            "partial_scores_calibrated": False,
            "random_choice_baseline": {
                band: {
                    "items": len(values),
                    "strict_accuracy": statistics.mean(v[0] for v in values),
                    "partial_score": statistics.mean(v[1] for v in values),
                }
                for band, values in sorted(random_baselines.items())
            },
            "random_choice_assumption": "Uniform choice among each item's displayed options; item-equal means. Bands0..4 are [0,20),[20,40),[40,60),[60,80),[80,100]. Not model performance.",
            "surface_length_heuristics": {
                name: {
                    band: {
                        "items": len(values),
                        "strict_accuracy": statistics.mean(v[0] for v in values),
                        "partial_score": statistics.mean(v[1] for v in values),
                    }
                    for band, values in sorted(groups.items())
                }
                for name, groups in length_baselines.items()
            },
            "surface_length_assumption": "Choose uniformly among tied longest/shortest options using character count, without interpreting text. Diagnostic shortcut baselines, not model performance or adoption thresholds.",
            "shortcut_check": "Length/ID/position are descriptive signals only; naturalness, tone and specificity still require independent review.",
        },
        "duplicates": {
            "normalized_exact_pairs": duplicates,
            "near_duplicate_candidates": imported.get("near_duplicate_candidates"),
            "near_duplicate_method": imported.get("near_duplicate_method"),
            "semantic_status": "No automatic semantic-uniqueness guarantee; attach independent record-level reviews.",
        },
        "validation_limits": [
            "Difficulty is authored and uncalibrated; observed distributions are not adoption thresholds.",
            "Human review/evaluator agreement/model discrimination are not established by structural checks.",
            "Histogram targets must never cause artificial difficulty or conversation padding.",
        ],
    }
