"""The model comparison: samples, scoring, runner and report. No network, no LLM."""

import shutil
from pathlib import Path

import pytest
import yaml

from app.llm.base import LLMError, Usage
from app.marketplaces.sahibinden import SahibindenMarketplace
from app.schemas import CarGuess
from evals import runner, samples
from evals.report import ModelReport, evaluate, percentile_90, rank, render
from evals.runner import Budget, ResultStore, request_key, run
from evals.samples import Group, Label, Sample
from evals.scoring import Outcome, score

SITE = SahibindenMarketplace()
GOLF = Label(is_car=True, make="Volkswagen", model="Golf", series="VII", year=2015)
NO_CAR = Label(is_car=False)


def car(make="Volkswagen", model="Golf", **fields) -> CarGuess:
    return CarGuess(is_car=True, make=make, model=model, confidence=0.9, **fields)


def outcome(label, guess):
    return score(label, guess, SITE).outcome


# --- scoring ---


@pytest.mark.parametrize(
    ("label", "guess"),
    [
        (GOLF, car()),
        (GOLF, car("VW", "Golf VII")),
        (GOLF, car(year_min=2013, year_max=2017, series="VII")),  # the year filter is ignored
        (Label(True, "BMW", "3 Series"), car("BMW", "320i")),
        (Label(True, "Mercedes-Benz", "G63 AMG"), car("Mercedes", "G Class")),
        (Label(True, "Fiat", "Egea", ("Tipo",)), car("Fiat", "Tipo")),
        (Label(True, "Audi", "RS7"), car("Audi", "RS 7")),
    ],
)
def test_right_car(label, guess):
    assert outcome(label, guess) is Outcome.CORRECT


@pytest.mark.parametrize(
    "guess", [car(model="Polo"), car("Skoda", "Octavia"), car("Skoda", None)]
)
def test_wrong_car(guess):
    assert outcome(GOLF, guess) is Outcome.WRONG


def test_similar_models_are_different_cars():
    assert outcome(Label(True, "Fiat", "Egea"), car("Fiat", "Egea Cross")) is Outcome.WRONG
    assert outcome(Label(True, "BMW", "M3"), car("BMW", "3 Series")) is Outcome.WRONG


def test_only_the_make_is_right():
    result = score(GOLF, car(model=None), SITE)
    assert (result.outcome, result.make_ok) == (Outcome.MAKE_PAGE, True)
    assert outcome(GOLF, car(model="Unknown Model 9")) is Outcome.MAKE_PAGE


def test_right_name_without_a_page_on_the_site():
    label = Label(is_car=True, make="Volkswagen", model="Unknown Model 9")
    assert outcome(label, car(model="unknown model-9")) is Outcome.CORRECT
    assert outcome(label, car(model="Other Model 8")) is Outcome.MAKE_PAGE


def test_nothing_found():
    assert outcome(GOLF, None) is Outcome.NOT_FOUND
    assert outcome(GOLF, CarGuess(is_car=False)) is Outcome.NOT_FOUND
    assert outcome(GOLF, car("No Such Make")) is Outcome.NOT_FOUND


def test_reel_without_a_car():
    assert outcome(NO_CAR, CarGuess(is_car=False)) is Outcome.CORRECT
    assert outcome(NO_CAR, car()) is Outcome.WRONG
    assert outcome(NO_CAR, None) is Outcome.NOT_FOUND


@pytest.mark.parametrize(
    ("series", "expected"),
    [
        ("VII", True), ("Mk7", True), ("Mk 7.5", True), ("7th generation", True),
        ("MK7 facelift", True), ("5G", True), ("VIII", False), ("Mk8", False), (None, False),
    ],
)  # fmt: skip
def test_series(series, expected):
    label = Label(True, "Volkswagen", "Golf", series="VII", series_aliases=("5G",))
    assert score(label, car(series=series), SITE).series_ok is expected


def test_series_is_not_scored_without_an_answer():
    assert score(Label(True, "Volkswagen", "Golf"), car(series="VII"), SITE).series_ok is None
    assert score(GOLF, car(model="Polo", series="VII"), SITE).series_ok is None


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [(2012, 2017, True), (2015, 2015, True), (2012, None, True), (2016, 2020, False),
     (2010, 2014, False), (None, 2020, None)],
)  # fmt: skip
def test_years(low, high, expected):
    assert score(GOLF, car(year_min=low, year_max=high), SITE).year_ok is expected


def test_every_labelled_car_has_a_page_of_its_own():
    cars_text = (Path(__file__).parents[1] / "data" / "eval_cars.yaml").read_text(encoding="utf-8")
    cars = yaml.safe_load(cars_text)
    for entry in cars:
        guess = car(entry["make"], entry["model"])
        make_page = SITE.search_url(guess.model_copy(update={"model": None}))
        assert SITE.search_url(guess) != make_page, entry


# --- samples ---


def write_yaml(path: Path, data) -> None:
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def reel(sample_id, source, **fields):
    return {
        "id": sample_id, "file": f"{sample_id}.mp4", "caption": "text", "label_source": source,
        "is_car": True, "make": "Audi", "model": "A4", "series": None,
        "year_min": None, "year_max": None, **fields,
    }  # fmt: skip


def photo(number, model, category, **fields):
    return {
        "id": f"c{number}", "file": f"c{number}.jpg", "label_source": "commons", "is_car": True,
        "make": "Renault", "model": model, "aliases": [], "series": "IV", "category": category,
        "year_min": 2015, "year_max": 2015, **fields,
    }  # fmt: skip


def test_reels(tmp_path):
    entries = [
        reel("a", "caption", text_in_video=True),
        reel("b", "non_car", is_car=False),
        reel("c", "hashtag"),
        reel("d", None),
    ]
    write_yaml(tmp_path / "labels.yaml", entries)
    for entry in entries:
        (tmp_path / entry["file"]).write_bytes(entry["id"].encode())
    loaded = samples.load_reels(tmp_path)
    assert [(s.id, s.group, s.caption) for s in loaded] == [
        ("a", Group.REEL_A, ""), ("a", Group.REEL_B, "text"),
        ("b", Group.REEL_A, ""), ("b", Group.REEL_B, "text"),
        ("c", Group.HASHTAG_A, ""), ("c", Group.HASHTAG_B, "text"),
    ]  # fmt: skip
    assert loaded[0].label.text_in_video and not loaded[2].label.text_in_video


def make_photos(tmp_path, data=b"jpeg"):
    entries = [photo(1, "Clio", "Clio IV"), photo(2, "Clio", "Clio IV"), photo(3, "Megane", "M")]
    write_yaml(tmp_path / "labels.yaml", entries)
    write_yaml(tmp_path / "cars.yaml", [{"category": "Clio IV", "series_aliases": ["X98"]},
                                        {"category": "M"}])  # fmt: skip
    for entry in entries:
        (tmp_path / entry["file"]).write_bytes(data)
    return samples.load_photos(tmp_path, tmp_path / "cars.yaml")


def test_photos(tmp_path):
    photos = make_photos(tmp_path)
    assert photos[0].label.series_aliases == ("X98",)
    assert photos[2].label.series_aliases == ()
    assert photos[0].label.year == 2015
    assert photos[0].frames() == [b"jpeg"]
    assert [p.id for p in samples.one_per_model(photos)] == ["c1", "c3"]


def test_hard_photos_are_made_once(tmp_path, monkeypatch):
    commands = []
    monkeypatch.setattr(samples, "find_tool", lambda name: name)
    monkeypatch.setattr(samples, "run_tool", lambda cmd, timeout: commands.append(cmd) or b"hard")
    photos = make_photos(tmp_path)
    first = samples.hard_photos(photos, tmp_path / "hard")
    second = samples.hard_photos(photos, tmp_path / "hard")
    assert len(commands) == 3
    assert [s.frames() for s in second] == [[b"hard"]] * 3
    assert {s.group for s in first} == {Group.HARD}
    assert first[0].source_key != photos[0].source_key


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_hard_photo_is_a_small_vertical_jpeg(tmp_path):
    source = tmp_path / "wide.jpg"
    samples.run_tool(
        [samples.find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
         "testsrc=size=960x640", "-frames:v", "1", str(source)], timeout=30,
    )  # fmt: skip
    samples._degrade(source, tmp_path / "hard.jpg")
    size = samples.run_tool(
        [samples.find_tool("ffprobe"), "-v", "error", "-show_entries", "stream=width,height",
         "-of", "csv=p=0", str(tmp_path / "hard.jpg")], timeout=30,
    )  # fmt: skip
    assert size.decode().strip() == "480,600"


# --- runner ---


class FakeLLM:
    """Answers with the given guesses; an exception is raised, with or without a bill."""

    def __init__(self, answers, on_usage, cost=0.01):
        self.answers, self.on_usage, self.cost, self.calls = list(answers), on_usage, cost, 0

    def identify_car(self, frames, caption):
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else car()
        if answer == "down":
            raise LLMError("no connection")
        self.on_usage(Usage("m", 10, 5, 0, self.cost, "Upstream"))
        if answer == "bad":
            raise LLMError("not JSON")
        return answer


def make_samples(tmp_path, count=3, group=Group.PHOTO, label=GOLF):
    file = tmp_path / "x.jpg"
    file.write_bytes(b"jpeg")
    return [Sample(f"s{i}", group, file, f"key{i}", "", label) for i in range(count)]


def run_once(tmp_path, items, answers=(), limit=1.0, cost=0.01):
    store = ResultStore(tmp_path / "eval" / "results.jsonl")
    budget = Budget(limit)
    llms, logs = [], []

    def make_llm(model, on_usage):
        llms.append(FakeLLM(answers, on_usage, cost))
        return llms[-1]

    run(["m"], items, effort="low", store=store, budget=budget, make_llm=make_llm, log=logs.append)
    return store, budget, llms[0].calls, logs


def test_answers_are_never_paid_for_twice(tmp_path):
    items = make_samples(tmp_path)
    _, budget, calls, logs = run_once(tmp_path, items, [car(), "bad", car(model="Polo")])
    assert (calls, round(budget.spent, 3)) == (3, 0.03)
    assert logs == ["m: done"]
    store, budget, calls, _ = run_once(tmp_path, items)
    assert (calls, budget.spent) == (0, 0)
    results = [store.get(request_key("m", "low", item)) for item in items]
    assert [r.car() and r.car().model for r in results] == ["Golf", None, "Polo"]
    assert results[1].error == "not JSON"
    assert results[0].provider == "Upstream"


def test_failed_requests_are_asked_again(tmp_path):
    items = make_samples(tmp_path)
    _, _, calls, logs = run_once(tmp_path, items, [car(), "down", car()])
    assert calls == 3 and "no connection" in logs[0]
    _, _, calls, _ = run_once(tmp_path, items)
    assert calls == 1


def test_stops_after_failures_in_a_row(tmp_path):
    _, _, calls, logs = run_once(tmp_path, make_samples(tmp_path, 9), ["down"] * 9)
    assert calls == runner.MAX_FAILURES_IN_A_ROW
    assert logs[-1] == "m: stopped, too many errors"


def test_stops_at_the_spending_limit(tmp_path):
    _, _, calls, logs = run_once(tmp_path, make_samples(tmp_path, 9), limit=0.015)
    assert calls == 2
    assert logs == ["m: stopped, spending limit reached"]


def test_stops_if_the_cost_is_unknown(tmp_path):
    store, _, calls, _ = run_once(tmp_path, items := make_samples(tmp_path), cost=None)
    assert calls == 1
    assert store.get(request_key("m", "low", items[0]))


def test_a_crash_does_not_stop_the_other_models(tmp_path):
    items, logs = make_samples(tmp_path), []
    store = ResultStore(tmp_path / "results.jsonl")

    def make_llm(model, on_usage):
        if model == "broken":
            raise RuntimeError("boom")
        return FakeLLM([], on_usage)

    run(["broken", "m"], items, effort="low", store=store, budget=Budget(1), make_llm=make_llm,
        log=logs.append)  # fmt: skip
    assert sorted(logs) == ["broken: crashed, RuntimeError: boom", "m: done"]


def test_a_cut_off_line_is_ignored(tmp_path):
    items = make_samples(tmp_path, 1)
    run_once(tmp_path, items)
    path = tmp_path / "eval" / "results.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + '{"key": "ab', encoding="utf-8")
    assert ResultStore(path).get(request_key("m", "low", items[0]))


def test_request_key_depends_on_the_question(tmp_path, monkeypatch):
    item, other = make_samples(tmp_path, 2)
    captioned = Sample(item.id, item.group, item.file, item.source_key, "caption", item.label)
    keys = {
        request_key("m", "low", item), request_key("n", "low", item),
        request_key("m", None, item), request_key("m", "low", other),
        request_key("m", "low", captioned),
    }  # fmt: skip
    monkeypatch.setattr(runner, "SYSTEM_PROMPT", "new prompt")
    assert len(keys | {request_key("m", "low", item)}) == 6


# --- report ---


@pytest.fixture(autouse=True)
def no_real_videos(monkeypatch):
    monkeypatch.setattr(samples, "extract_frames", lambda video, count, side: [b"frame"])



def test_report(tmp_path):
    items = make_samples(tmp_path, 2) + make_samples(tmp_path, 1, Group.REEL_A, NO_CAR)
    items[2] = Sample("r", Group.REEL_A, items[2].file, "reel", "", NO_CAR)
    years = {"year_min": 2013, "year_max": 2017, "series": "Mk7"}
    answers = [car(**years), car(model="Polo"), CarGuess(is_car=False)]
    store, *_ = run_once(tmp_path, items, answers)
    report = evaluate("m", items, "low", store, SITE)
    assert (report.points, report.missing) == (2, 0)
    assert (report.reel_cost, round(report.total_cost, 3)) == (0.01, 0.03)
    text = render([report, evaluate("n", items, "low", store, SITE)])
    assert "| m | 2/3 (%67) | 1/2 (%50) | 1/1 (%100) | 0 | 0 |" in text
    assert "| n | 0/3 (%0) | 0/2 (%0) | 0/1 (%0) | 3 | 0 |" in text
    assert "Upstream 3" in text
    assert "| 0.80 | 1 | 1 (%100) |" in text
    assert "| 0.95 | 0 | - |" in text
    assert "| Fotoğraf | s1 | wrong | Volkswagen Golf | Volkswagen / Polo / - / - | 0.90 |" in text


def test_hashtag_reels_do_not_count_as_points(tmp_path):
    items = make_samples(tmp_path, 1, Group.HASHTAG_A)
    store, *_ = run_once(tmp_path, items)
    assert evaluate("m", items, "low", store, SITE).points == 0


def test_the_cheaper_model_wins_a_tie(tmp_path):
    items = make_samples(tmp_path, 1, Group.REEL_A)
    cheap, costly = tmp_path / "cheap", tmp_path / "costly"
    reports = []
    for folder, cost in ((costly, 0.02), (cheap, 0.001)):
        store, *_ = run_once(folder, items, cost=cost)
        reports.append(evaluate("m", items, "low", store, SITE))
    assert rank([*reports, ModelReport("z", items, [])])[0] is reports[1]


def test_percentile_90():
    assert percentile_90([]) == 0.0
    assert percentile_90([4.0]) == 4.0
    assert percentile_90([float(i) for i in range(11)]) == 9.0
