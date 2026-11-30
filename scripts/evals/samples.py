"""Load the labelled photos and reels that the models are tested on."""

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from app.media import extract_frames, find_tool, run_tool

FRAME_COUNT = 6
MAX_SIDE = 1024
# Photos as a reel would show them: vertical crop, small, dark, slightly blurred.
HARD_FILTER = (
    "crop='min(iw,ih*4/5)':'min(ih,iw*5/4)',scale=480:-2,"
    "eq=brightness=-0.12:contrast=0.85,gblur=sigma=1.2"
)
HARD_TIMEOUT_S = 30

Json = dict[str, Any]


class Group(StrEnum):
    PHOTO = "photo"
    HARD = "hard"
    REEL_A = "reel_a"  # caption hidden
    REEL_B = "reel_b"
    HASHTAG_A = "hashtag_a"  # the label is only a hashtag; reported separately
    HASHTAG_B = "hashtag_b"


REEL_GROUPS = {Group.REEL_A, Group.REEL_B, Group.HASHTAG_A, Group.HASHTAG_B}


@dataclass(frozen=True)
class Label:
    is_car: bool
    make: str | None = None
    model: str | None = None
    aliases: tuple[str, ...] = ()
    series: str | None = None
    series_aliases: tuple[str, ...] = ()
    year: int | None = None
    text_in_video: bool = False  # the model name is readable in the frames


@dataclass(frozen=True)
class Sample:
    id: str
    group: Group
    file: Path
    source_key: str  # identifies the exact images that are sent
    caption: str
    label: Label

    def frames(self) -> list[bytes]:
        if self.group in REEL_GROUPS:
            return list(_video_frames(self.file))
        return [self.file.read_bytes()]


def load_photos(folder: Path, cars_file: Path) -> list[Sample]:
    aliases = {
        car["category"]: tuple(str(alias) for alias in car.get("series_aliases", []))
        for car in _load_yaml(cars_file)
    }
    return [
        _sample(
            entry,
            Group.PHOTO,
            folder / entry["file"],
            _digest(folder / entry["file"]),
            series_aliases=aliases.get(entry["category"], ()),
        )
        for entry in _load_yaml(folder / "labels.yaml")
    ]


def one_per_model(photos: list[Sample]) -> list[Sample]:
    """Return the first photo of every make and model."""
    first: dict[tuple[str | None, str | None], Sample] = {}
    for photo in photos:
        first.setdefault((photo.label.make, photo.label.model), photo)
    return list(first.values())


def hard_photos(photos: list[Sample], folder: Path) -> list[Sample]:
    """Return degraded copies of `photos`, creating the missing files."""
    folder.mkdir(parents=True, exist_ok=True)
    version = hashlib.sha256(HARD_FILTER.encode()).hexdigest()[:8]
    hard = []
    for photo in photos:
        target = folder / f"{photo.file.stem}_{photo.source_key[:8]}_{version}.jpg"
        if not target.exists():
            _degrade(photo.file, target)
        key = f"{photo.source_key}|{HARD_FILTER}"
        hard.append(Sample(photo.id, Group.HARD, target, key, photo.caption, photo.label))
    return hard


def load_reels(folder: Path) -> list[Sample]:
    """Return every reel with an answer twice: without (A) and with (B) its caption."""
    samples = []
    for entry in _load_yaml(folder / "labels.yaml"):
        match entry["label_source"]:
            case "caption" | "non_car":
                groups = (Group.REEL_A, Group.REEL_B)
            case "hashtag":
                groups = (Group.HASHTAG_A, Group.HASHTAG_B)
            case _:
                continue
        video = folder / entry["file"]
        key = f"{_digest(video)}|{FRAME_COUNT}x{MAX_SIDE}"
        samples += [
            _sample(entry, groups[0], video, key),
            _sample(entry, groups[1], video, key, caption=entry["caption"] or ""),
        ]
    return samples


def _sample(
    entry: Json,
    group: Group,
    file: Path,
    source_key: str,
    *,
    caption: str = "",
    series_aliases: tuple[str, ...] = (),
) -> Sample:
    label = Label(
        is_car=entry["is_car"],
        make=entry["make"],
        model=entry["model"],
        aliases=tuple(str(alias) for alias in entry.get("aliases", [])),
        series=entry["series"],
        series_aliases=series_aliases,
        year=entry["year_min"] if entry["year_min"] == entry["year_max"] else None,
        text_in_video=bool(entry.get("text_in_video")),
    )
    return Sample(entry["id"], group, file, source_key, caption, label)


def _degrade(source: Path, target: Path) -> None:
    data = run_tool(
        [
            find_tool("ffmpeg"), "-nostdin", "-v", "error", "-i", str(source.absolute()),
            "-frames:v", "1", "-vf", HARD_FILTER,
            "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-strict", "unofficial",
            "-q:v", "4", "-f", "image2pipe", "pipe:1",
        ],
        timeout=HARD_TIMEOUT_S,
    )  # fmt: skip
    temp = target.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(target)


@cache
def _video_frames(video: Path) -> tuple[bytes, ...]:
    return tuple(extract_frames(video, FRAME_COUNT, MAX_SIDE))


@cache
def _digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()


def _load_yaml(path: Path) -> list[Json]:
    return yaml.safe_load(path.read_text(encoding="utf-8-sig")) or []
