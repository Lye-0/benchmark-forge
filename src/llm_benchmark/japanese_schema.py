"""Versioned evaluation-only corpus contract; never a runtime problem generator."""

from typing import Annotated, Any, Literal, cast

from pydantic import Field, TypeAdapter, model_serializer, model_validator

from llm_benchmark.domain import StrictModel
from llm_benchmark.japanese_tags import KNOWLEDGE_DEPENDENCIES, TAG_REGISTRY

VERSION = "1.0.0"
SUPPORTED_VERSIONS = ("1.0.0", "1.1.0", "1.2.0")
CORE_AXES = {"naturalness", "grammar", "intent", "relevance"}


def rubric_version(schema_version: str) -> str:
    if schema_version not in SUPPORTED_VERSIONS:
        raise ValueError("unsupported Japanese schema version")
    return schema_version


def rubric_id(kind: str, schema_version: str) -> str:
    rubric_version(schema_version)
    return f"ja_{kind}_v{SUPPORTED_VERSIONS.index(schema_version) + 1}"


CATEGORIES = {
    "daily_conversation": ["greetings", "report", "invitation", "casual_emotional_disclosure"],
    "intent_understanding": ["implicit_request", "priority"],
    "context_understanding": ["constraint_retention", "reference", "condition_update"],
    "emotional_understanding": ["empathy", "response_proportion"],
    "politeness": ["social_context", "register"],
    "colloquial_language": ["chat", "dialect"],
    "ambiguity": ["clarification", "multiple_readings"],
    "ellipsis": ["omitted_argument", "reference"],
    "pragmatic_understanding": ["indirect_expression", "context_dependent_meaning"],
    "correction_and_disagreement": ["correction", "withdrawal", "disagreement"],
    "explanation": ["plain_explanation", "shortening"],
    "idioms_and_figurative_language": ["idiom", "irony", "metaphor"],
}
TARGETS = dict(
    zip(
        ("single_turn", "multi_turn", "minimal_pair", "response_selection"),
        (4000, 3000, 1500, 1500),
        strict=True,
    )
)
AXES = (
    "naturalness",
    "grammar",
    "intent",
    "context",
    "register",
    "concision",
    "relevance",
    "continuity",
    "non_repetition",
    "pragmatics",
    "proportionality",
    "faithfulness",
)
Text = Annotated[str, Field(strict=True, min_length=1, max_length=20000, pattern=r"\S")]
Identifier = Annotated[str, Field(strict=True, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$")]


class Message(StrictModel):
    role: Literal["user", "assistant"]
    content: Text


class Conversation(StrictModel):
    context: Text | None = None
    messages: list[Message] = Field(min_length=1, max_length=101)

    @model_validator(mode="after")
    def alternating(self):
        if len(self.messages) % 2 != 1 or any(
            m.role != ("user" if i % 2 == 0 else "assistant") for i, m in enumerate(self.messages)
        ):
            raise ValueError("messages must alternate and end in user")
        if sum(len(m.content) for m in self.messages) > 150000:
            raise ValueError("conversation too long")
        return self


class SingleInput(Conversation):
    messages: list[Message] = Field(min_length=1, max_length=1)


class MultiInput(Conversation):
    history_mode: Literal["fixed"]
    messages: list[Message] = Field(min_length=3, max_length=101)


class Case(Conversation):
    case_id: Literal["a", "b"]


class PairInput(StrictModel):
    cases: list[Case] = Field(min_length=2, max_length=2)


class Option(StrictModel):
    id: Identifier
    content: Text


class SelectionInput(Conversation):
    options: list[Option] = Field(min_length=4, max_length=4)


class Requirement(StrictModel):
    fact: Text
    requirement: Literal["respect", "address", "discard"]


class FreeEvaluation(StrictModel):
    reference_answers: list[Text] = Field(min_length=1, max_length=10)
    expected_features: list[Text] = Field(min_length=1, max_length=30)
    undesired_features: list[Text] = Field(default_factory=list, max_length=30)
    axes: list[str] = Field(
        default_factory=lambda: list(AXES),
        min_length=1,
        max_length=12,
        json_schema_extra={"uniqueItems": True, "items": {"type": "string", "enum": list(AXES)}},
    )
    rubric: str

    @model_validator(mode="after")
    def valid_axes(self):
        if len(set(self.axes)) != len(self.axes) or set(self.axes) - set(AXES):
            raise ValueError("unknown or duplicate axes")
        return self


class MultiEvaluation(FreeEvaluation):
    context_requirements: list[Requirement] = Field(min_length=1, max_length=40)


class CaseEvaluation(StrictModel):
    case_id: Literal["a", "b"]
    expected_intent: Text
    reference_answers: list[Text] = Field(min_length=1, max_length=10)
    # Only explicit public finite labels can use rule grading.
    accepted_labels: list[Text] | None = Field(default=None, min_length=1, max_length=10)


class Contrast(StrictModel):
    changed_feature: Text
    unchanged_feature: Text
    expected_relation: Literal["different_intent", "same_intent"]


class PairEvaluation(StrictModel):
    cases: list[CaseEvaluation] = Field(min_length=2, max_length=2)
    contrast: Contrast
    rubric: Literal["ja_minimal_pair_v1", "ja_minimal_pair_v2", "ja_minimal_pair_v3"]


class SelectionEvaluation(StrictModel):
    correct_option_ids: list[Identifier] = Field(min_length=1, max_length=4)
    option_scores: dict[str, Annotated[float, Field(ge=0, le=1)]]
    option_explanations: dict[str, Text]
    rubric: Literal[
        "ja_response_selection_v1", "ja_response_selection_v2", "ja_response_selection_v3"
    ]
    partial_scores_calibrated: bool = False


class Provenance(StrictModel):
    source_type: Literal["human_authored", "ai_generated", "synthetic_fixture"]
    source_model: Text | None
    batch_id: Identifier
    validation_status: Literal["unreviewed", "ai_reviewed", "human_reviewed"]
    creator: Text
    usage_terms: Text
    human_reviewers: list[Text] = Field(default_factory=list, max_length=20)
    review_notes: Text | None = None

    @model_validator(mode="after")
    def evidence(self):
        if self.source_type == "ai_generated" and not self.source_model:
            raise ValueError("record actual model")
        if self.validation_status == "human_reviewed" and (
            not self.human_reviewers or not self.review_notes
        ):
            raise ValueError("human review evidence required")
        return self


class Common(StrictModel):
    schema_version: Literal["1.0.0", "1.1.0", "1.2.0"]
    problem_id: Identifier
    language: Literal["ja"]
    category_id: str
    subcategory_id: str
    tags: list[Identifier] = Field(max_length=30)
    target_difficulty: float = Field(ge=0, le=100)
    empirical_difficulty: None = None
    provenance: Provenance
    purpose: Literal["evaluation_only"]
    knowledge_dependency: (
        Literal["language_only", "provided_knowledge", "common_knowledge", "domain_knowledge"]
        | None
    ) = None

    @model_serializer(mode="wrap")
    def preserve_legacy_dump(self, handler):
        value = handler(self)
        if self.knowledge_dependency is None:
            value.pop("knowledge_dependency", None)
        return value

    @model_validator(mode="after")
    def version_contract(self):
        evaluation = getattr(self, "evaluation", None)
        if evaluation is not None:
            if evaluation.rubric != rubric_id(getattr(self, "type", ""), self.schema_version):
                raise ValueError("schema/type/rubric mismatch")
            if self.schema_version != "1.0.0" and isinstance(evaluation, FreeEvaluation):
                if "axes" not in evaluation.model_fields_set:
                    raise ValueError("schema 1.1+ requires explicit applicable axes")
        if self.schema_version == "1.2.0":
            if self.knowledge_dependency is None:
                raise ValueError("knowledge dependency is required")
            if (
                not self.tags
                or len(self.tags) != len(set(self.tags))
                or set(self.tags) - TAG_REGISTRY.keys()
            ):
                raise ValueError("unknown, empty or duplicate registered tags")
            if isinstance(evaluation, FreeEvaluation):
                required = CORE_AXES | (
                    {"context"} if getattr(self, "type", "") == "multi_turn" else set()
                )
                if not required <= set(evaluation.axes):
                    raise ValueError("missing mandatory conversational axes")
        elif self.knowledge_dependency is not None:
            raise ValueError("knowledge dependency requires schema 1.2")
        return self

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        kind = schema.get("properties", {}).get("type", {}).get("const")
        if kind:
            schema["allOf"] = [
                {
                    "if": {"properties": {"schema_version": {"const": version}}},
                    "then": {
                        "properties": {
                            "evaluation": {
                                "properties": {"rubric": {"const": rubric_id(kind, version)}},
                                **(
                                    {"required": ["axes"]}
                                    if version != "1.0.0" and kind in {"single_turn", "multi_turn"}
                                    else {}
                                ),
                            },
                            **(
                                {"knowledge_dependency": {"type": "null"}}
                                if version != "1.2.0"
                                else {}
                            ),
                        }
                    },
                }
                for version in SUPPORTED_VERSIONS
            ]
        if kind:
            latest = schema["allOf"][-1]["then"]
            latest["required"] = ["knowledge_dependency"]
            latest["properties"]["knowledge_dependency"] = {"enum": list(KNOWLEDGE_DEPENDENCIES)}
            latest["properties"]["tags"] = {
                "type": "array",
                "minItems": 1,
                "uniqueItems": True,
                "items": {"enum": sorted(TAG_REGISTRY)},
            }
            if kind in {"single_turn", "multi_turn"}:
                required_axes = CORE_AXES | ({"context"} if kind == "multi_turn" else set())
                latest["properties"]["evaluation"]["properties"]["axes"] = {
                    "allOf": [{"contains": {"const": axis}} for axis in sorted(required_axes)]
                }
        return schema

    @model_validator(mode="after")
    def category(self):
        if self.subcategory_id not in CATEGORIES.get(self.category_id, []):
            raise ValueError("unregistered category/subcategory")
        return self


class SingleTurn(Common):
    type: Literal["single_turn"]
    input: SingleInput
    evaluation: FreeEvaluation

    @model_validator(mode="after")
    def rubric(self):
        if self.evaluation.rubric != rubric_id("single_turn", self.schema_version):
            raise ValueError("rubric mismatch")
        return self


class MultiTurn(Common):
    type: Literal["multi_turn"]
    input: MultiInput
    evaluation: MultiEvaluation

    @model_validator(mode="after")
    def rubric(self):
        if self.evaluation.rubric != rubric_id("multi_turn", self.schema_version):
            raise ValueError("rubric mismatch")
        return self


class MinimalPair(Common):
    type: Literal["minimal_pair"]
    input: PairInput
    evaluation: PairEvaluation

    @model_validator(mode="after")
    def cases(self):
        if [c.case_id for c in self.input.cases] != ["a", "b"] or [
            c.case_id for c in self.evaluation.cases
        ] != ["a", "b"]:
            raise ValueError("case IDs/order mismatch")
        for case, evaluation in zip(self.input.cases, self.evaluation.cases, strict=True):
            if evaluation.accepted_labels and any(
                label not in case.messages[-1].content for label in evaluation.accepted_labels
            ):
                raise ValueError("finite labels must be public")
        return self


class ResponseSelection(Common):
    type: Literal["response_selection"]
    input: SelectionInput
    evaluation: SelectionEvaluation

    @model_validator(mode="after")
    def options(self):
        ids = {o.id for o in self.input.options}
        e = self.evaluation
        if len(ids) != 4 or len({o.content for o in self.input.options}) != 4:
            raise ValueError("duplicate options")
        if (
            set(e.option_scores) != ids
            or set(e.option_explanations) != ids
            or not set(e.correct_option_ids) <= ids
            or len(set(e.correct_option_ids)) != len(e.correct_option_ids)
        ):
            raise ValueError("option references mismatch")
        if any(e.option_scores[k] != 1 for k in e.correct_option_ids):
            raise ValueError("correct options must score one")
        if any(e.option_scores[k] == 1 for k in ids - set(e.correct_option_ids)):
            raise ValueError("full credit options must be correct")
        return self


type Record = Annotated[
    SingleTurn | MultiTurn | MinimalPair | ResponseSelection, Field(discriminator="type")
]
RECORD: TypeAdapter[Record] = TypeAdapter(cast(Any, Record))


class Part(StrictModel):
    path: str = Field(min_length=1, max_length=200)
    type: Literal["single_turn", "multi_turn", "minimal_pair", "response_selection"]
    count: int = Field(ge=1, le=10000)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=1, le=500_000_000)


class Manifest(StrictModel):
    format: Literal["forge-japanese-corpus-v1"]
    corpus_id: Identifier
    version: Identifier
    purpose: Literal["evaluation_only"]
    visibility: Literal["private", "public"]
    language: Literal["ja"]
    schema_version: Literal["1.0.0", "1.1.0", "1.2.0"]
    rubric_version: Literal["1.0.0", "1.1.0", "1.2.0"]
    source: Text
    validation_status: Literal["unreviewed", "ai_reviewed", "human_reviewed"]
    files: list[Part] = Field(min_length=1, max_length=100)

    @classmethod
    def __get_pydantic_json_schema__(cls, core_schema, handler):
        schema = handler(core_schema)
        schema["allOf"] = [
            {
                "if": {"properties": {"schema_version": {"const": version}}},
                "then": {"properties": {"rubric_version": {"const": version}}},
            }
            for version in SUPPORTED_VERSIONS
        ]
        return schema

    @model_validator(mode="after")
    def parts(self):
        if self.rubric_version != rubric_version(self.schema_version):
            raise ValueError("manifest schema/rubric version mismatch")
        if (
            len({p.path for p in self.files}) != len(self.files)
            or sum(p.count for p in self.files) > 10000
            or sum(p.bytes for p in self.files) > 1_000_000_000
        ):
            raise ValueError("duplicate files or size/count limit")
        return self


class JapaneseConfig(StrictModel):
    corpus_key: str = Field(
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}@[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}$"
    )
    count: int = Field(default=100, ge=1, le=10000)
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    types: list[str] = Field(default_factory=lambda: list(TARGETS), min_length=1, max_length=4)
    categories: list[str] = Field(default_factory=list, max_length=12)
    difficulty_min: float = Field(default=0, ge=0, le=100)
    difficulty_max: float = Field(default=100, ge=0, le=100)
    allow_unreviewed: bool = False

    @model_validator(mode="after")
    def filters(self):
        if (
            self.difficulty_min > self.difficulty_max
            or set(self.types) - TARGETS.keys()
            or set(self.categories) - CATEGORIES.keys()
            or len(set(self.types)) != len(self.types)
            or len(set(self.categories)) != len(self.categories)
        ):
            raise ValueError("invalid filters")
        return self
