"""Download the sample reels and draft their labels.

Reads samples/urls.txt, downloads each video with yt-dlp (no login, no cookies)
and adds a draft entry to samples/labels.yaml. Drafts use the caption text only,
never the video, and stay `verified: false` until `label_source` is filled in
(see PLAN.md). Existing entries are never changed, so it is safe to run again.
"""

import re
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit, urlunsplit

import yaml

SAMPLES_DIR = Path(__file__).resolve().parent.parent / "samples"
VIDEO_SUFFIXES = {".mp4", ".mov", ".webm", ".mkv"}
DELAY_S = 3.0

REEL_PATH = re.compile(r"/(?:reels?|p|tv)/([A-Za-z0-9_-]+)")
SAFE_ID = re.compile(r"[^A-Za-z0-9_-]+")
YEAR = re.compile(r"(?<!\d)(?:19[5-9]\d|20[0-3]\d)(?!\d)")

# Caption keyword -> make. Matched as whole words, so "#bmw" hits but "bmwx" does not.
# Seat needs the hashtag because "seat" is also an English word.
MAKES = {
    "alfa romeo": "Alfa Romeo", "audi": "Audi", "bmw": "BMW", "byd": "BYD",
    "chery": "Chery", "chevrolet": "Chevrolet", "citroen": "Citroen", "citroën": "Citroen",
    "cupra": "Cupra", "dacia": "Dacia", "ferrari": "Ferrari", "fiat": "Fiat",
    "ford": "Ford", "honda": "Honda", "hyundai": "Hyundai", "jaguar": "Jaguar",
    "jeep": "Jeep", "kia": "Kia", "lamborghini": "Lamborghini", "land rover": "Land Rover",
    "range rover": "Land Rover", "lexus": "Lexus", "maserati": "Maserati", "mazda": "Mazda",
    "mercedes": "Mercedes-Benz", "mercedes-benz": "Mercedes-Benz", "mini cooper": "Mini",
    "mitsubishi": "Mitsubishi", "nissan": "Nissan", "opel": "Opel", "peugeot": "Peugeot",
    "porsche": "Porsche", "renault": "Renault", "#seat": "Seat", "skoda": "Skoda",
    "škoda": "Skoda", "subaru": "Subaru", "suzuki": "Suzuki", "tesla": "Tesla",
    "togg": "Togg", "toyota": "Toyota", "volkswagen": "Volkswagen", "vw": "Volkswagen",
    "volvo": "Volvo",
}  # fmt: skip


class Reel(NamedTuple):
    id: str
    url: str


Downloader = Callable[[Reel, Path], str]


def parse_urls(text: str) -> list[Reel]:
    """Parse urls.txt: skip comments, drop tracking parameters and duplicates."""
    reels: dict[str, Reel] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        reel = _parse_url(line)
        reels.setdefault(reel.id, reel)
    return list(reels.values())


def _parse_url(url: str) -> Reel:
    parts = urlsplit(url)
    match = REEL_PATH.search(parts.path)
    if match and (parts.hostname or "").removeprefix("www.") == "instagram.com":
        # The query only carries a share id that identifies the sharer.
        return Reel(match[1], f"https://www.instagram.com/reel/{match[1]}/")
    # Other sites may keep the video id in the query (e.g. YouTube's ?v=).
    tail = f"{parts.path.rstrip('/').rsplit('/', 1)[-1]}_{parts.query}"
    reel_id = SAFE_ID.sub("_", tail).strip("_") or "video"
    return Reel(reel_id, urlunsplit(parts._replace(fragment="")))


def draft_from_caption(caption: str) -> dict[str, Any]:
    """Guess make and year from caption text. Ambiguous fields stay None."""
    text = caption.replace("İ", "i").lower()
    makes = {
        make for word, make in MAKES.items() if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text)
    }
    years = {int(year) for year in YEAR.findall(caption)}
    make = makes.pop() if len(makes) == 1 else None
    year = years.pop() if len(years) == 1 else None
    return {
        "is_car": True if make else None,
        "make": make,
        "model": None,
        "series": None,
        "variant": None,
        "year_min": year,
        "year_max": year,
    }


def new_entry(sample_id: str, file: str, url: str | None, caption: str) -> dict[str, Any]:
    return {
        "id": sample_id,
        "file": file,
        "url": url,
        "caption": caption,
        "verified": False,
        "label_source": None,
        **draft_from_caption(caption),
        "notes": None,
    }


def load_labels(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or []
    if not isinstance(data, list):
        raise ValueError(f"{path} must contain a list of samples")
    return data


def save_labels(path: Path, labels: list[dict[str, Any]]) -> None:
    text = yaml.safe_dump(labels, allow_unicode=True, sort_keys=False, width=100)
    temp = path.with_suffix(".tmp")
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def find_video(samples_dir: Path, sample_id: str) -> Path | None:
    return next((p for p in _videos(samples_dir) if p.stem == sample_id), None)


def _videos(samples_dir: Path) -> list[Path]:
    return sorted(p for p in samples_dir.iterdir() if p.suffix.lower() in VIDEO_SUFFIXES)


def download_with_ytdlp(reel: Reel, samples_dir: Path) -> str:
    """Download one video as <id>.<ext> and return its caption."""
    from yt_dlp import YoutubeDL

    options = {
        "outtmpl": {"default": str(samples_dir / f"{reel.id}.%(ext)s")},
        # A single ready-made file, so no merge step (and no ffmpeg) is needed.
        "format": "best[ext=mp4]/best/bestvideo",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 2,
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(reel.url, download=True)
    return (info or {}).get("description") or ""


def fetch(
    samples_dir: Path,
    download: Downloader = download_with_ytdlp,
    delay: float = DELAY_S,
) -> dict[str, str]:
    """Download missing samples and update labels.yaml. Returns {url: error}."""
    labels_path = samples_dir / "labels.yaml"
    labels = load_labels(labels_path)
    known_ids = {label["id"] for label in labels}
    labelled_files = {label["file"] for label in labels}
    failures: dict[str, str] = {}
    requests = 0

    def add(sample_id: str, file: str, url: str | None, caption: str) -> None:
        labels.append(new_entry(sample_id, file, url, caption))
        known_ids.add(sample_id)
        labelled_files.add(file)
        save_labels(labels_path, labels)  # after each video, so a crash loses nothing

    for reel in parse_urls((samples_dir / "urls.txt").read_text(encoding="utf-8-sig")):
        video = find_video(samples_dir, reel.id)
        caption = ""
        if video is None:
            if requests:
                time.sleep(delay)
            requests += 1
            try:
                caption = download(reel, samples_dir)
            except Exception as exc:  # one bad link must not stop the rest
                failures[reel.url] = " ".join(str(exc).split())
                print(f"FAILED  {reel.id}: {failures[reel.url]}")
                continue
            video = find_video(samples_dir, reel.id)
            if video is None:
                failures[reel.url] = "download finished but no video file was found"
                print(f"FAILED  {reel.id}: {failures[reel.url]}")
                continue
            print(f"OK      {reel.id}")
        else:
            print(f"EXISTS  {reel.id}")
        if reel.id not in known_ids:
            add(reel.id, video.name, reel.url, caption)

    # Videos saved by hand under any other name still need a label entry.
    for video in _videos(samples_dir):
        if video.name not in labelled_files and video.stem not in known_ids:
            add(video.stem, video.name, None, "")

    _write_failures(samples_dir / "failed.txt", failures)
    return failures


def _write_failures(path: Path, failures: dict[str, str]) -> None:
    if not failures:
        path.unlink(missing_ok=True)
        return
    lines = [f"{url}\n  # {error}" for url, error in failures.items()]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    if not (SAMPLES_DIR / "urls.txt").exists():
        print(f"Missing {SAMPLES_DIR / 'urls.txt'}", file=sys.stderr)
        return 2
    failures = fetch(SAMPLES_DIR)
    labels = load_labels(SAMPLES_DIR / "labels.yaml")
    unverified = sum(not label.get("verified") for label in labels)
    print(f"\n{len(labels)} labelled samples, {unverified} not verified yet.")
    if failures:
        print(f"{len(failures)} links failed, see samples/failed.txt.")
        print("Save those videos by hand as samples/<id>.mp4 and run this again.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
