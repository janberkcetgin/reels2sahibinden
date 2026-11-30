"""Build the labelled photo test set from Wikimedia Commons.

For each car in data/eval_cars.yaml, picks a few openly licensed photos from its
Commons category. A photo is used only if its file name also names the car, so
every label rests on two human-written sources and never on a model's opinion.

These photos only test the bot; nothing is trained on them.
"""

import html
import re
import sys
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import yaml

from app.schemas import MIN_YEAR

ROOT = Path(__file__).resolve().parent.parent
CARS_FILE = ROOT / "data" / "eval_cars.yaml"
OUT_DIR = ROOT / "samples" / "commons"

API = "https://commons.wikimedia.org/w/api.php"
IMAGE_HOSTS = {"upload.wikimedia.org", "thumb.wikimedia.org"}
USER_AGENT = "car-eval-sample-fetcher/0.1 (python-httpx)"
PHOTOS_PER_CAR = 3
THUMB_WIDTH = 960  # a standard Commons thumbnail size
MIN_WIDTH = 800
DELAY_S = 2.0
MAX_ATTEMPTS = 4

# File names showing something other than the outside of one whole car.
NOT_A_CAR_VIEW = re.compile(
    r"interi|innenraum|wnetrze|cockpit|\bdash|radio|dyno|handle|steering|console|engine|motorraum|"
    r"badge|emblem|logo|\bwheels?\b|felge|\brims?\b|\btrim\b|\bsill\b|\bseats?\b|\bboot\b|"
    r"\btrunk\b|kofferraum|headlight|taillight|detail|tunnel|button|\bkeys?\b|\bplate\b|"
    r"crash|wreck|accident|"
    r"cutaway|chassis|concept|clay|model car|diecast|drawing|\bvs\b"
)
LICENSE_OK = re.compile(r"^(cc0|cc by(-sa)? \d|public domain)", re.I)
LEADING_YEAR = re.compile(r"^((?:19|20)\d\d)(?= )")

Json = dict[str, Any]
Fetch = Callable[[str, dict[str, str] | None], httpx.Response]


def fold(text: str) -> str:
    """Lowercase, drop accents, and turn separators into single spaces."""
    text = text.replace("ı", "i").replace("İ", "I")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def names_car(title: str, car: Json) -> bool:
    """True if a file title names both the make and the model."""
    words = f" {fold(title)} "
    makes = [car["make"], *MAKE_ALIASES.get(car["make"], [])]
    models = [car["model"], *car.get("aliases", [])]
    return any(f" {fold(m)} " in words for m in makes) and any(
        # "320" must also match "320i" and "320d".
        re.search(rf" {re.escape(fold(str(m)))}{'[a-z]?' if str(m).isdigit() else ''} ", words)
        for m in models
    )


MAKE_ALIASES = {"Volkswagen": ["VW"], "Mercedes-Benz": ["Mercedes"]}


def names_other_car(title: str, car: Json, cars: list[Json]) -> bool:
    """True if the title names another generation, or a longer model name.

    For example "Tipo Cross" also contains "Tipo", but is a different model.
    """
    words = f" {fold(title)} "
    others = {
        fold(c["series"])
        for c in cars
        if c["series"] and (c["make"], c["model"]) == (car["make"], car["model"])
    } - {fold(car["series"] or "")}
    longer_models = [
        c
        for c in cars
        if c["make"] == car["make"] and c["model"].startswith(car["model"] + " ")
    ]
    return any(f" {series} " in words for series in others) or any(
        names_car(title, c) for c in longer_models
    )


def is_usable(title: str, info: Json, car: Json) -> bool:
    license_name = _meta(info, "LicenseShortName")
    return (
        info.get("mime") == "image/jpeg"
        and info.get("width", 0) >= MIN_WIDTH
        and bool(LICENSE_OK.match(license_name))
        and names_car(title, car)
        and not NOT_A_CAR_VIEW.search(fold(title))
    )


def candidates(pages: list[Json], car: Json, cars: list[Json]) -> list[Json]:
    """All usable photos in title order, at most one per author."""
    chosen: list[Json] = []
    authors: set[str] = set()
    for page in sorted(pages, key=lambda p: p["title"]):
        info = (page.get("imageinfo") or [{}])[0]
        author = _author(info)
        title = _stem(page["title"])
        if author in authors or not is_usable(title, info, car):
            continue
        if names_other_car(title, car, cars):
            continue
        authors.add(author)
        chosen.append(page)
    return chosen


def make_label(page: Json, car: Json) -> Json:
    info = page["imageinfo"][0]
    title = _stem(page["title"])
    match = LEADING_YEAR.match(title)
    year = int(match[1]) if match and int(match[1]) >= MIN_YEAR else None
    return {
        "id": f"commons_{page['pageid']}",
        "file": f"commons_{page['pageid']}.jpg",
        "label_source": "commons",
        "is_car": True,
        "make": car["make"],
        "model": car["model"],
        "aliases": [str(alias) for alias in car.get("aliases", [])],
        "series": car["series"],
        "year_min": year,
        "year_max": year,
        "title": title,
        "category": car["category"],
        "url": info["descriptionurl"],
        "author": _author(info),
        "license": _meta(info, "LicenseShortName"),
        "license_url": _meta(info, "LicenseUrl") or None,
    }


def _stem(title: str) -> str:
    return title.removeprefix("File:").rsplit(".", 1)[0]


def _author(info: Json) -> str:
    return _meta(info, "Artist") or info.get("user") or "unknown"


def _meta(info: Json, key: str) -> str:
    value = str(info.get("extmetadata", {}).get(key, {}).get("value", ""))
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", value)).split())


def list_photos(fetch: Fetch, category: str) -> list[Json]:
    params = {
        "action": "query", "format": "json", "formatversion": "2",
        "generator": "categorymembers", "gcmtitle": f"Category:{category}",
        "gcmtype": "file", "gcmlimit": "200",
        "prop": "imageinfo", "iiprop": "url|mime|size|user|extmetadata",
        "iiurlwidth": str(THUMB_WIDTH),
        "iiextmetadatafilter": "Artist|LicenseShortName|LicenseUrl",
    }  # fmt: skip
    pages: dict[int, Json] = {}
    while True:
        data = fetch(API, params).json()
        if "error" in data:
            raise RuntimeError(f"Commons API: {data['error'].get('info')}")
        for page in data.get("query", {}).get("pages", []):
            # A page can be split over several responses; keep the one with details.
            if page.get("imageinfo") or page["pageid"] not in pages:
                pages[page["pageid"]] = page
        if "continue" not in data:
            return list(pages.values())
        params = {**params, **data["continue"]}


def polite_fetch(client: httpx.Client, delay: float = DELAY_S) -> Fetch:
    """GET with a pause before every request and back-off when throttled."""

    def fetch(url: str, params: dict[str, str] | None = None) -> httpx.Response:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            time.sleep(delay)
            response = client.get(url, params=params)
            if response.status_code not in (429, 503) or attempt == MAX_ATTEMPTS:
                break
            retry_after = response.headers.get("retry-after", "")
            time.sleep(min(int(retry_after) if retry_after.isdigit() else 10 * attempt, 120))
        response.raise_for_status()
        return response

    return fetch


def download(fetch: Fetch, page: Json, path: Path) -> None:
    info = page["imageinfo"][0]
    url = info.get("thumburl") or info["url"]
    if httpx.URL(url).scheme != "https" or httpx.URL(url).host not in IMAGE_HOSTS:
        raise RuntimeError(f"Unexpected image address: {url}")
    data = fetch(url, None).content
    if not data.startswith(b"\xff\xd8\xff"):
        raise RuntimeError("not a JPEG")
    temp = path.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(path)


def build(fetch: Fetch, cars: list[Json], out_dir: Path, count: int = PHOTOS_PER_CAR) -> list[str]:
    """Top every car up to `count` photos. Returns the problems found."""
    out_dir.mkdir(parents=True, exist_ok=True)
    labels_path = out_dir / "labels.yaml"
    labels: list[Json] = []
    if labels_path.exists():
        labels = yaml.safe_load(labels_path.read_text(encoding="utf-8-sig")) or []
    problems: list[str] = []
    for car in cars:
        category = car["category"]
        have = [label for label in labels if label["category"] == category]
        if len(have) >= count:
            continue
        have_authors = {label["author"] for label in have}
        added: list[Json] = []
        try:
            pages = list_photos(fetch, category)
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            problems.append(f"{category}: {exc}")
            continue
        for page in candidates(pages, car, cars):
            if len(have) + len(added) == count:
                break
            label = make_label(page, car)
            if label["author"] in have_authors:
                continue
            try:
                download(fetch, page, out_dir / label["file"])
            except (httpx.HTTPError, RuntimeError) as exc:
                problems.append(f"{category}: {label['title']}: {exc}")
                continue
            added.append(label)
        print(f"{len(added)} of {len(pages):>3} photos  {category}")
        if not have and not added:
            problems.append(f"{category}: no usable photo")
        labels += added
        _save(labels_path, labels)
    return problems


def _save(path: Path, labels: list[Json]) -> None:
    temp = path.with_suffix(".tmp")
    text = yaml.safe_dump(labels, allow_unicode=True, sort_keys=False, width=100)
    temp.write_text(text, encoding="utf-8")
    temp.replace(path)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    cars = yaml.safe_load(CARS_FILE.read_text(encoding="utf-8"))
    with httpx.Client(
        headers={"User-Agent": USER_AGENT}, timeout=30, follow_redirects=True
    ) as client:
        problems = build(polite_fetch(client), cars, OUT_DIR)
    for problem in problems:
        print(f"PROBLEM {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
