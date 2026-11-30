"""Measure how far the caption alone can be trusted (small cost, about $0.05).

    python scripts/measure_caption.py                # ask what is missing, then report
    python scripts/measure_caption.py --report-only

The threshold rule was fixed before the first run, see PLAN.md "2b sonucu". Answers
are kept in samples/eval/caption_only.jsonl; delete it after changing the model or
the prompt.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.config import ConfigError, load_settings
from app.llm.base import LLMError, Usage, VisionLLM
from app.llm.factory import create_llm
from app.marketplaces.base import Marketplace
from app.marketplaces.factory import create_marketplace
from app.pipeline import is_confident_match, link_guess
from app.schemas import CarGuess
from evals.samples import Label
from evals.scoring import Outcome, score

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
OUT_FILE = SAMPLES_DIR / "eval" / "caption_only.jsonl"
REPEATS = 3
CANDIDATES = (0.60, 0.70, 0.80, 0.85, 0.90, 0.95)


@dataclass(frozen=True)
class CaptionSample:
    id: str
    source: str  # caption | hashtag | non_car | unlabelled
    caption: str
    label: Label | None


def load_captions(folder: Path) -> list[CaptionSample]:
    """Every reel that has a caption, then the captions that really came by webhook."""
    entries = yaml.safe_load((folder / "labels.yaml").read_text(encoding="utf-8-sig"))
    samples = [_from_label(entry) for entry in entries if (entry["caption"] or "").strip()]
    for file in sorted((folder / "webhooks").glob("*.json")):
        payload = json.loads(file.read_text(encoding="utf-8"))
        for attachment in _attachments(payload):
            caption = attachment.get("payload", {}).get("title") or ""
            if attachment.get("type") == "ig_reel" and caption.strip():
                samples.append(CaptionSample(file.stem, "webhook", caption, None))
    return samples


def _from_label(entry: dict[str, Any]) -> CaptionSample:
    source = entry["label_source"]
    if source is None:
        return CaptionSample(entry["id"], "unlabelled", entry["caption"], None)
    label = Label(
        is_car=entry["is_car"],
        make=entry["make"],
        model=entry["model"],
        aliases=tuple(str(alias) for alias in entry.get("aliases", [])),
    )
    return CaptionSample(entry["id"], source, entry["caption"], label)


def _attachments(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        attachment
        for entry in payload["entry"]
        for event in entry.get("messaging", [])
        for attachment in event.get("message", {}).get("attachments", [])
    ]


def ask(samples: list[CaptionSample], llm: VisionLLM, usages: list[Usage], path: Path) -> None:
    """Ask every missing (sample, repeat) and append the answers."""
    done = {(row["id"], row["repeat"]) for row in read(path)}
    path.parent.mkdir(parents=True, exist_ok=True)
    for sample in samples:
        for repeat in range(REPEATS):
            if (sample.id, repeat) in done:
                continue
            usages.clear()
            try:
                guess = llm.identify_car([], sample.caption).model_dump(mode="json")
            except LLMError as exc:
                print(f"{sample.id}: {exc}")
                guess = None
                if not usages:  # not billed; ask again next time
                    continue
            cost = usages[-1].cost if usages else None
            row = {"id": sample.id, "repeat": repeat, "guess": guess, "cost": cost}
            with path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")


def read(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def report(samples: list[CaptionSample], rows: list[dict[str, Any]], site: Marketplace) -> str:
    by_id = {sample.id: sample for sample in samples}
    lines, judged = [], []
    for row in rows:
        sample = by_id.get(row["id"])
        if sample is None or row["guess"] is None:
            continue
        guess = CarGuess.model_validate(row["guess"])
        result = link_guess(guess, site)
        verdict = _verdict(sample, guess, site)
        judged.append((sample, result, verdict))
        lines.append(
            f"{sample.source:10} {sample.id:22} {verdict:8} {guess.confidence:.2f} "
            f"{guess.make or '-'} / {guess.model or '-'}"
        )
    lines.append("")
    for limit in CANDIDATES:
        accepted = [(s, v) for s, r, v in judged if is_confident_match(r, limit)]
        right = sum(v == "right" for _, v in accepted)
        wrong = sum(v == "wrong" for _, v in accepted)
        unlabelled = sum(s.source == "unlabelled" for s, _ in accepted)
        webhook = sum(s.source == "webhook" for s, _ in accepted)
        reels = len({s.id for s, _ in accepted if s.source not in ("unlabelled", "webhook")})
        lines.append(
            f"eşik {limit:.2f}: kabul {len(accepted)} (doğru {right}, yanlış {wrong}, "
            f"etiketsiz reel {unlabelled}, webhook {webhook}); etiketli reel {reels}"
        )
    lines.append(f"maliyet ${sum(row['cost'] or 0 for row in rows):.4f}")
    return "\n".join(lines)


def _verdict(sample: CaptionSample, guess: CarGuess, site: Marketplace) -> str:
    if sample.label is None:
        return "no label"
    return "right" if score(sample.label, guess, site).outcome is Outcome.CORRECT else "wrong"


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Açıklamadan tanımayı ölçer (küçük ücretli).")
    parser.add_argument("--report-only", action="store_true", help="istek gönderme")
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        samples = load_captions(SAMPLES_DIR)
        if not args.report_only:
            usages: list[Usage] = []
            ask(samples, create_llm(settings, on_usage=usages.append), usages, OUT_FILE)
        site = create_marketplace(settings)
    except ConfigError as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 2
    print(report(samples, read(OUT_FILE), site))
    return 0


if __name__ == "__main__":
    sys.exit(main())
