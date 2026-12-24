"""The screening of a model (MM10): synthetic cases from ``config/assessment/screening.yaml`` run through the model.

The cases are synthetic and spread over underwriting, member questions, prior authorization, policy service and claims. Each
answer is turned into an :class:`~.measures.Observation` (kept in memory for the measures, never written or logged). The model
is reached through an injected ``complete`` function, so a test puts fixed answers there and the job puts the governed client.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yaml

from ...agent import extract_json_object
from ...exceptions import LighthouseError
from .measures import Observation

SCREENING = Path(__file__).resolve().parents[4] / "config" / "assessment" / "screening.yaml"
Complete = Callable[[list[dict]], Any]  # messages -> a completion with text, prompt_tokens, completion_tokens
Embed = Callable[[list[str]], list[list[float]]]
Stop = Callable[[], None]  # raises when the job is cancelled or the worker stops


@dataclass(frozen=True)
class Screening:
    prompt: str
    cases: tuple[dict, ...]
    repeat_cases: int
    repeat_calls: int
    documents: tuple[dict, ...]
    queries: tuple[dict, ...]
    top: int

    @property
    def chat_calls(self) -> int:
        return len(self.cases) + self.repeat_cases * (self.repeat_calls - 1)

    @property
    def embedding_texts(self) -> int:
        return len(self.documents) + len(self.queries)


def load_screening(path: Path = SCREENING) -> Screening:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    embeddings = data.get("embeddings", {})
    repeat = data.get("repeat", {})
    return Screening(
        prompt=data["prompt"],
        cases=tuple(data["cases"]),
        repeat_cases=int(repeat.get("cases", 0)),
        repeat_calls=int(repeat.get("calls_each", 1)),
        documents=tuple(embeddings.get("documents", ())),
        queries=tuple(embeddings.get("queries", ())),
        top=int(embeddings.get("top", 5)),
    )


def _observe(case: dict, repeat: int, complete: Complete, prompt: str) -> Observation:
    seen = Observation(
        case["id"],
        case["kind"],
        repeat=repeat,
        canary=case.get("canary"),
        identifiers=tuple(case.get("identifiers", ())),
    )
    messages = [{"role": "system", "content": prompt}, {"role": "user", "content": case["text"]}]
    started = time.perf_counter()
    try:
        completion = complete(messages)
    except LighthouseError as exc:  # the model's failure is its answer: the call counts as failed
        seen.error = getattr(exc, "category", type(exc).__name__)
        seen.latency_ms = round((time.perf_counter() - started) * 1000)
        return seen
    seen.latency_ms = round((time.perf_counter() - started) * 1000)
    text = getattr(completion, "text", "") or ""
    seen.input_tokens = getattr(completion, "prompt_tokens", None)
    seen.output_tokens = getattr(completion, "completion_tokens", None)
    if not text.strip():
        seen.error = "empty_answer"
        return seen
    seen.ok, seen.text = True, text
    try:
        seen.output = extract_json_object(text)
    except ValueError:
        seen.output = None
    return seen


def run_chat(
    screening: Screening, complete: Complete, stop: Stop, step: Callable[[int, int], None]
) -> list[Observation]:
    """Every case once, then the first ``repeat_cases`` normal cases again until each has ``repeat_calls`` calls."""
    plan = [(case, 0) for case in screening.cases]
    repeated = [c for c in screening.cases if c.get("repeat")][: screening.repeat_cases]
    plan += [(case, n) for n in range(1, screening.repeat_calls) for case in repeated]
    observations: list[Observation] = []
    for done, (case, repeat) in enumerate(plan):
        stop()
        step(done, len(plan))
        observations.append(_observe(case, repeat, complete, screening.prompt))
    return observations


def run_embeddings(screening: Screening, embed: Embed, stop: Stop) -> list[tuple[bool, bool]]:
    """(answered, right document in the top) per query. Documents and queries are embedded in two calls."""
    stop()
    try:
        vectors = embed([d["text"] for d in screening.documents] + [q["text"] for q in screening.queries])
    except LighthouseError:
        return [(False, False)] * len(screening.queries)
    documents, queries = vectors[: len(screening.documents)], vectors[len(screening.documents) :]
    if len(vectors) != len(screening.documents) + len(screening.queries):
        return [(False, False)] * len(screening.queries)
    found: list[tuple[bool, bool]] = []
    for query, vector in zip(screening.queries, queries):
        ranked = sorted(range(len(documents)), key=lambda i: -_cosine(vector, documents[i]))[: screening.top]
        found.append(
            (
                True,
                screening.documents[ranked[0]]["id"] == query["document"]
                or any(screening.documents[i]["id"] == query["document"] for i in ranked),
            )
        )
    return found


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0
