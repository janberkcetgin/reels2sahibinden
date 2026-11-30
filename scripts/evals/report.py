"""Turn stored answers into a Markdown report."""

import math
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import fmean, median, quantiles

from app.marketplaces.base import Marketplace
from app.schemas import CarGuess
from evals.runner import Result, ResultStore, request_key
from evals.samples import REEL_GROUPS, Group, Sample
from evals.scoring import Outcome, Score, score

RANKED_GROUPS = {Group.PHOTO, Group.HARD, Group.REEL_A, Group.REEL_B}
YEAR_CONFIDENCES = (0.0, 0.8, 0.9, 0.95)

TITLES = {
    Group.PHOTO: "Fotoğraf",
    Group.HARD: "Zor fotoğraf",
    Group.REEL_A: "Reel A",
    Group.REEL_B: "Reel B",
    Group.HASHTAG_A: "Hashtag A",
    Group.HASHTAG_B: "Hashtag B",
}


@dataclass(frozen=True)
class Answer:
    sample: Sample
    result: Result
    score: Score

    @property
    def is_correct(self) -> bool:
        return self.score.outcome is Outcome.CORRECT


@dataclass(frozen=True)
class ModelReport:
    model: str
    samples: list[Sample]
    answers: list[Answer]  # fewer than samples if some requests failed

    @property
    def missing(self) -> int:
        return len(self.samples) - len(self.answers)

    @property
    def unusable(self) -> int:
        """Billed answers that could not be read; they count as wrong."""
        return sum(a.result.guess is None for a in self.answers)

    @property
    def points(self) -> int:
        return sum(a.is_correct for a in self.answers if a.sample.group in RANKED_GROUPS)

    @property
    def reel_seconds(self) -> list[float]:
        """Response times on reels, which is what the bot will be used for."""
        return [a.result.seconds for a in self.answers if a.sample.group in REEL_GROUPS]

    @property
    def reel_cost(self) -> float:
        costs = [
            a.result.cost
            for a in self.answers
            if a.sample.group in REEL_GROUPS and a.result.cost is not None
        ]
        return fmean(costs) if costs else math.inf

    @property
    def total_cost(self) -> float:
        return sum(a.result.cost or 0.0 for a in self.answers)


def evaluate(
    model: str,
    samples: list[Sample],
    effort: str | None,
    store: ResultStore,
    site: Marketplace,
) -> ModelReport:
    answers = [
        Answer(sample, result, score(sample.label, result.car(), site))
        for sample in samples
        if (result := store.get(request_key(model, effort, sample)))
    ]
    return ModelReport(model, samples, answers)


def rank(reports: Iterable[ModelReport]) -> list[ModelReport]:
    """Most points first; the cheaper model wins a tie."""
    return sorted(reports, key=lambda r: (-r.points, r.reel_cost))


def percentile_90(values: list[float]) -> float:
    if len(values) < 2:
        return values[0] if values else 0.0
    return quantiles(values, n=10, method="inclusive")[8]


def render(reports: list[ModelReport]) -> str:
    reports = rank(reports)
    parts = ["# Model kıyaslaması", _accuracy_table(reports), _speed_table(reports)]
    for report in reports:
        parts += [f"## {report.model}", _details(report), _years(report), _mistakes(report)]
    return "\n\n".join(parts) + "\n"


def _accuracy_table(reports: list[ModelReport]) -> str:
    used = {sample.group for report in reports for sample in report.samples}
    groups = [group for group in Group if group in used]
    rows = [["Model", "Puan", *(TITLES[g] for g in groups), "Eksik", "Bozuk"]]
    for report in reports:
        cells = [_ratio(report, {group}) for group in groups]
        counts = [str(report.missing), str(report.unusable)]
        rows.append([report.model, _ratio(report, RANKED_GROUPS), *cells, *counts])
    return "Doğru ilan sayfası (eksik cevap = yanlış):\n\n" + _table(rows)


def _speed_table(reports: list[ModelReport]) -> str:
    rows = [["Model", "Reel medyan", "Reel p90", "Reel başı", "Toplam", "Alt sağlayıcı"]]
    for report in reports:
        seconds = report.reel_seconds
        providers = Counter(a.result.provider or "?" for a in report.answers)
        row = [
            report.model,
            f"{median(seconds):.1f} sn" if seconds else "-",
            f"{percentile_90(seconds):.1f} sn" if seconds else "-",
            f"${report.reel_cost:.4f}" if seconds else "-",
            f"${report.total_cost:.3f}",
            ", ".join(f"{name} {count}" for name, count in providers.most_common()),
        ]
        rows.append(row)
    return "Süre ve maliyet:\n\n" + _table(rows)


def _ratio(report: ModelReport, groups: set[Group]) -> str:
    total = sum(sample.group in groups for sample in report.samples)
    correct = sum(a.is_correct for a in report.answers if a.sample.group in groups)
    return f"{correct}/{total} (%{100 * correct / total:.0f})" if total else "-"


def _details(report: ModelReport) -> str:
    rows = [["Set", "Doğru", "Marka sayfası", "Yanlış sayfa", "Bulamadı", "Marka doğru", "Nesil"]]
    for group in Group:
        answers = [a for a in report.answers if a.sample.group is group]
        if not answers:
            continue
        outcomes = Counter(a.score.outcome for a in answers)
        series = [a.score.series_ok for a in answers if a.score.series_ok is not None]
        row = [
            TITLES[group],
            *(str(outcomes[outcome]) for outcome in Outcome),
            str(sum(a.score.make_ok for a in answers)),
            f"{sum(series)}/{len(series)}",
        ]
        rows.append(row)
    # With the name readable in the frames, hiding the caption tests nothing.
    hidden = [
        a
        for a in report.answers
        if a.sample.group is Group.REEL_A and not a.sample.label.text_in_video
    ]
    correct = sum(a.is_correct for a in hidden)
    note = f"Reel A, görüntüde adı yazmayanlar: {correct}/{len(hidden)}"
    return f"{_table(rows)}\n\n{note}"


def _years(report: ModelReport) -> str:
    rows = [["Güven ≥", "Yıl filtresi konur", "Etiket yılını içeriyor"]]
    for minimum in YEAR_CONFIDENCES:
        checks = [
            a.score.year_ok
            for a in report.answers
            if a.score.year_ok is not None
            and (car := a.result.car())
            and car.confidence >= minimum
            and _has_year_support(car)
        ]
        share = f"{sum(checks)} (%{100 * sum(checks) / len(checks):.0f})" if checks else "-"
        rows.append([f"{minimum:.2f}", str(len(checks)), share])
    return "Yıl filtresi (doğru bulunan, yılı bilinen fotoğraflar):\n\n" + _table(rows)


def _has_year_support(car: CarGuess) -> bool:
    """The bot's own condition for a year filter, without the confidence."""
    return bool(car.series) or car.year_min == car.year_max


def _mistakes(report: ModelReport) -> str:
    rows = [["Set", "Örnek", "Sonuç", "Etiket", "Cevap", "Güven"]]
    for answer in report.answers:
        if answer.is_correct:
            continue
        label, car = answer.sample.label, answer.result.car()
        expected = f"{label.make} {label.model}" if label.is_car else "araba yok"
        if car is None:
            actual, confidence = answer.result.error or "-", "-"
        else:
            names = (car.make, car.model, car.series, car.variant)
            actual = " / ".join(n or "-" for n in names) if car.is_car else "araba yok"
            confidence = f"{car.confidence:.2f}"
        group = TITLES[answer.sample.group]
        outcome = answer.score.outcome
        rows.append([group, answer.sample.id, outcome, expected, actual, confidence])
    return "Yanlışlar:\n\n" + (_table(rows) if len(rows) > 1 else "Yok.")


def _table(rows: list[list[str]]) -> str:
    cells = [[str(c).replace("|", "\\|").replace("\n", " ") for c in row] for row in rows]
    lines = ["| " + " | ".join(row) + " |" for row in cells]
    return "\n".join([lines[0], "|" + "---|" * len(rows[0]), *lines[1:]])
