"""Compare vision models on the labelled photos and reels (costs real money).

    python scripts/eval_models.py --stage prelim --dry-run
    python scripts/eval_models.py --stage final --models a/b,c/d --max-cost 5

Answers are kept in samples/eval/results.jsonl, so a second run only asks what
is missing. See PLAN.md for the sets and the selection rules.
"""

import argparse
import sys
from pathlib import Path

from app.config import ConfigError, Settings, load_settings
from app.llm.base import UsageCallback, VisionLLM
from app.llm.factory import create_llm
from app.marketplaces.factory import create_marketplace
from app.media import MediaError
from evals.report import evaluate, render
from evals.runner import Budget, ResultStore, request_key, run
from evals.samples import Sample, hard_photos, load_photos, load_reels, one_per_model

ROOT = Path(__file__).resolve().parent.parent
SAMPLES_DIR = ROOT / "samples"
CARS_FILE = ROOT / "data" / "eval_cars.yaml"
OUT_DIR = SAMPLES_DIR / "eval"

MODELS = [
    "anthropic/claude-sonnet-5.5",
    "google/gemini-4-hydrogen",
    "qwen/qwen3.8-flash",
    "anthropic/claude-haiku-5.5",
    "openai/gpt-6-luna",
    "z-ai/glm-5.3-flash",
]


def load_samples(stage: str, limit: int | None = None) -> list[Sample]:
    photos = load_photos(SAMPLES_DIR / "commons", CARS_FILE)
    if stage == "prelim":
        samples = one_per_model(photos)
    else:
        samples = photos + hard_photos(photos, SAMPLES_DIR / "commons_hard")
    return (samples + load_reels(SAMPLES_DIR))[:limit]


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    args = _parse_args(argv)
    models = args.models.split(",") if args.models else MODELS
    try:
        settings = load_settings()
        effort = settings.llm_reasoning_effort
        samples = load_samples(args.stage, args.limit)
        store = ResultStore(OUT_DIR / "results.jsonl")
        for model in models:
            stored = sum(bool(store.get(request_key(model, effort, s))) for s in samples)
            print(f"{model}: {len(samples)} requests, {stored} already stored")
        if args.dry_run:
            return 0
        if not args.report_only:
            budget = Budget(args.max_cost)
            run(
                models,
                samples,
                effort=effort,
                store=store,
                budget=budget,
                make_llm=lambda model, on_usage: _make_llm(settings, model, on_usage),
            )
            print(f"Spent ${budget.spent:.3f}")
        site = create_marketplace(settings)
    except (ConfigError, MediaError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    report = render([evaluate(model, samples, effort, store, site) for model in models])
    path = OUT_DIR / f"report_{args.stage}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    print(report.split("\n## ", 1)[0])
    print(f"Full report: {path}")
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compare vision models (costs real money).")
    parser.add_argument("--stage", choices=["prelim", "final"], required=True)
    parser.add_argument("--models", help="comma separated; default: all six")
    parser.add_argument("--max-cost", type=float, default=1.0, help="USD limit for this run")
    parser.add_argument("--limit", type=int, help="only the first N samples")
    parser.add_argument("--dry-run", action="store_true", help="only count the requests")
    parser.add_argument("--report-only", action="store_true", help="send nothing")
    args = parser.parse_args(argv)
    if args.stage == "final" and not args.models:
        parser.error("--stage final needs --models")
    return args


def _make_llm(settings: Settings, model: str, on_usage: UsageCallback) -> VisionLLM:
    return create_llm(settings.model_copy(update={"llm_model": model}), on_usage)


if __name__ == "__main__":
    sys.exit(main())
