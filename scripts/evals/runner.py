"""Ask the models, keeping every billed answer so that nothing is paid for twice."""

import hashlib
import json
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from app.llm.base import LLMError, Usage, UsageCallback, VisionLLM
from app.llm.parsing import car_guess_schema
from app.llm.prompt import SYSTEM_PROMPT, user_text
from app.schemas import CarGuess
from evals.samples import Sample

MAX_FAILURES_IN_A_ROW = 3

MakeLLM = Callable[[str, UsageCallback], VisionLLM]


@dataclass(frozen=True)
class Result:
    """One billed answer. `guess` is None if the answer was unusable."""

    key: str
    model: str
    sample: str
    group: str
    guess: dict[str, Any] | None
    error: str | None
    seconds: float
    cost: float | None
    input_tokens: int
    output_tokens: int
    provider: str | None

    def car(self) -> CarGuess | None:
        return None if self.guess is None else CarGuess.model_validate(self.guess)


def request_key(model: str, effort: str | None, sample: Sample) -> str:
    """Identify a request: the same key means the same question to the same model.

    Other request settings (app/llm/openai_compat.py) are not part of it: delete
    the stored results after changing those.
    """
    parts = [
        model, effort, SYSTEM_PROMPT, car_guess_schema(),
        user_text(sample.caption, 1), sample.source_key,
    ]  # fmt: skip
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


class ResultStore:
    """Append-only file with one Result per line."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._results: dict[str, Result] = {}
        if path.exists():
            with path.open(encoding="utf-8") as file:
                for line in file:
                    try:
                        result = Result(**json.loads(line))
                    except (ValueError, TypeError):  # blank, or cut off by a crash
                        continue
                    self._results[result.key] = result

    def get(self, key: str) -> Result | None:
        with self._lock:
            return self._results.get(key)

    def add(self, result: Result) -> None:
        line = json.dumps(asdict(result), ensure_ascii=False)
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as file:
                file.write(line + "\n")
            self._results[result.key] = result


class Budget:
    """Spending limit shared by all models, in USD."""

    def __init__(self, limit: float) -> None:
        self._limit = limit
        self._lock = threading.Lock()
        self.spent = 0.0

    def add(self, cost: float) -> None:
        with self._lock:
            self.spent += cost

    def is_used_up(self) -> bool:
        with self._lock:
            return self.spent >= self._limit


def run(
    models: list[str],
    samples: list[Sample],
    *,
    effort: str | None,
    store: ResultStore,
    budget: Budget,
    make_llm: MakeLLM,
    log: Callable[[str], None] = print,
) -> None:
    """Ask every model about every sample that has no stored answer yet.

    Models run side by side, but each one gets a single request at a time so that
    its response times are not distorted.
    """

    def run_model(model: str) -> None:
        try:
            end = _run_model(model, samples, effort, store, budget, make_llm, log)
        except Exception as exc:  # must not stop the other models
            end = f"crashed, {type(exc).__name__}: {exc}"
        log(f"{model}: {end}")

    with ThreadPoolExecutor(max_workers=max(len(models), 1)) as pool:
        list(pool.map(run_model, models))


def _run_model(
    model: str,
    samples: list[Sample],
    effort: str | None,
    store: ResultStore,
    budget: Budget,
    make_llm: MakeLLM,
    log: Callable[[str], None],
) -> str:
    """Return how the run ended."""
    usages: list[Usage] = []
    llm = make_llm(model, usages.append)
    failures = 0
    for sample in samples:
        key = request_key(model, effort, sample)
        if store.get(key):
            continue
        if budget.is_used_up():
            return "stopped, spending limit reached"
        usages.clear()
        guess, error = None, None
        frames = sample.frames()
        start = time.perf_counter()
        try:
            guess = llm.identify_car(frames, sample.caption)
        except LLMError as exc:
            error = str(exc)
        seconds = time.perf_counter() - start
        if not usages:  # no answer came back, so ask again next time
            log(f"{model}: {sample.group} {sample.id}: {error}")
            failures += 1
            if failures == MAX_FAILURES_IN_A_ROW:
                return "stopped, too many errors"
            continue
        failures = 0
        usage = usages[-1]
        store.add(
            Result(
                key=key,
                model=model,
                sample=sample.id,
                group=sample.group,
                guess=guess.model_dump(mode="json") if guess else None,
                error=error,
                seconds=round(seconds, 2),
                cost=usage.cost,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                provider=usage.provider,
            )
        )
        if usage.cost is None:  # the spending limit would not work
            return "stopped, the provider does not report the cost"
        budget.add(usage.cost)
    return "done"
