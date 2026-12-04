# Development rules

- Follow docs/IMPLEMENTATION_BRIEF.md and docs/WINDOWS_IMPLEMENTATION_BRIEF.md (Windows-native additions); record incomplete and unverified features honestly.
- Preserve deterministic generators for objectively verifiable tasks. Never call a model from those generators.
- Japanese conversation benchmarks may use human-authored or AI-authored fixed corpora prepared, validated, versioned and frozen before evaluation. Never generate problems during a run.
- Allow separate versioned human scoring and optional local LLM judges; keep evaluated model inputs free of references, rubrics and private metadata.
- Japanese corpora, judgments and evaluation signals are evaluation/research only: no training, fine-tuning, distillation, reinforcement learning or training-data selection.
- Record real provenance, validation scope, evaluator identity and conditions. Keep only the current manifest-listed Japanese evaluation corpus and its corpus-quality records in datasets/japanese/ under Git; keep actual evaluation logs, judgments, DBs, weights, credentials and personal data outside Git. Do not claim human review without evidence.
- Keep grading answers out of model inputs. Freeze and persist complete sets before evaluation.
- Default to localhost. Never execute submitted code or agent commands on the host.
- GPU, external accounts and paid APIs are optional. Fail closed if isolation is not verified.
- AI answer diagnostics use only a fresh Codex Cloud sub-agent given public problem text,
  with no inherited history or reference answers; keep reports outside production results.
- For newly spawned sub-agents, use gpt-6-astra with medium reasoning as requested by the user.
- Preserve credentials, model weights and local results outside Git. Do not choose a code license.
- Use existing isolated checkouts; do not create worktrees unless the user requests one.
- Run backend tests/lint/types and web tests/types/build before reporting completion.
- If creating commits, use Japanese Conventional Commits. No external deployment.

- Continue across phase boundaries without waiting for confirmation. Stop only for a necessary user decision/action, after completing independent work.
- When stopping, report the reached stage as N/7 (Phase 0–6), distinguish it from completed phases, and state the outstanding condition and required user action.
- For schema 1.2.0 Japanese corpora, require naturalness/grammar/intent/relevance for all ST/MT and context for MT; score every selected axis without N/A.
- Use the versioned canonical tag registry and explicit knowledge_dependency; keep knowledge and MT-history-length groups separate in reports. Never silently migrate legacy corpus hashes or scoring editions.
- Judge colloquial Japanese and dialect fairly; do not reward length, politeness, empathy or questions by default, or duplicate a penalty without independent evidence per axis.

- Repository Japanese corpora are public evaluation/research data under datasets/japanese/README.md. Preserve legacy corpus/manifest bytes and hashes; historical private markings do not override the current publication authorization. Never package local runs with a dataset release.

- Keep historical corpus releases in immutable Git tags, not version directories. New identity/layout uses a new corpus version; never relabel existing DB records or frozen sets.
