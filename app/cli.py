"""Command line: python -m app.cli video.mp4"""

import argparse
import json
import sys
import time
from pathlib import Path

from app.config import ConfigError, load_settings
from app.llm.base import LLMError, Usage
from app.llm.factory import create_llm
from app.marketplaces.catalog import CatalogError
from app.marketplaces.factory import create_marketplace
from app.media import MediaError, extract_frames
from app.pipeline import ReelResult, find_car
from app.reply import format_reply


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Videodaki arabayı tanır ve ilan sitesi için arama linki üretir.",
    )
    parser.add_argument("video", type=Path, help="video dosyası (mp4, mov, ...)")
    caption = parser.add_mutually_exclusive_group()
    caption.add_argument("--caption", metavar="METIN", default="", help="reel açıklaması")
    caption.add_argument(
        "--caption-file", type=Path, metavar="DOSYA",
        help="açıklamanın okunacağı UTF-8 metin dosyası",
    )
    parser.add_argument("--model", metavar="AD", help="LLM modeli (.env'deki LLM_MODEL yerine)")
    parser.add_argument("--json", action="store_true", help="sonucu JSON olarak yazdır")
    return parser


def main(argv: list[str] | None = None) -> int:
    _use_utf8(sys.stdout)
    _use_utf8(sys.stderr)
    args = build_parser().parse_args(argv)

    usages: list[Usage] = []
    frame_count = 0
    started = time.perf_counter()
    model = args.model or ""
    try:
        settings = load_settings()
        if args.model:
            settings = settings.model_copy(update={"llm_model": args.model})
        model = settings.llm_model
        llm = create_llm(settings, on_usage=usages.append)
        marketplace = create_marketplace(settings)
        caption = _read_caption(args)
        frames = extract_frames(args.video)
        frame_count = len(frames)
        result = find_car(frames, caption, llm, marketplace)
    except (ConfigError, CatalogError) as exc:
        return _fail(exc, 2)
    except (MediaError, LLMError, OSError, UnicodeDecodeError) as exc:
        if usages:  # the request was billed even though it failed
            _print_stats(model, frame_count, time.perf_counter() - started, usages)
        return _fail(exc, 1)

    print(_to_json(result) if args.json else format_reply(result))
    _print_stats(model, frame_count, time.perf_counter() - started, usages)
    return 0


def _read_caption(args: argparse.Namespace) -> str:
    if args.caption_file is None:
        return args.caption
    return args.caption_file.read_text(encoding="utf-8-sig")


def _to_json(result: ReelResult) -> str:
    data = {
        "guess": result.guess.model_dump(mode="json"),
        "url": result.url,
        "alternatives": [
            {"car": option.car.model_dump(mode="json"), "url": option.url}
            for option in result.alternatives
        ],
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def _print_stats(model: str, frames: int, seconds: float, usages: list[Usage]) -> None:
    """One stderr line: model, frames, seconds and the cost if reported."""
    parts = [model, f"{frames} kare", f"{seconds:.1f} sn"]
    costs = [usage.cost for usage in usages if usage.cost is not None]
    if costs:
        parts.append(f"${sum(costs):.4f}")
    print(" · ".join(parts), file=sys.stderr)


def _fail(exc: Exception, code: int) -> int:
    print(f"Hata: {exc}", file=sys.stderr)
    return code


def _use_utf8(stream: object) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(encoding="utf-8", errors="replace")
    except (ValueError, OSError):  # e.g. a captured stream that was already written to
        pass


if __name__ == "__main__":
    sys.exit(main())
