import json
from pathlib import Path

import pytest

from app import cli
from app.config import ConfigError, Settings
from app.llm.base import LLMError, Usage
from app.marketplaces.base import MarketplaceError
from app.marketplaces.catalog import CatalogError
from app.media import MediaError
from app.schemas import CarCandidate, CarGuess


class FakeLLM:
    def __init__(self, guess: CarGuess | Exception, on_usage=None, usage: Usage | None = None):
        self.guess = guess
        self.on_usage = on_usage
        self.usage = usage
        self.calls: list[tuple[list[bytes], str]] = []

    def identify_car(self, frames, caption):
        self.calls.append((frames, caption))
        if self.on_usage and self.usage:
            self.on_usage(self.usage)
        if isinstance(self.guess, Exception):
            raise self.guess
        return self.guess


class FakeMarketplace:
    name = "fake"

    def normalize(self, car):
        return car

    def links_model(self, car):
        return True

    def search_url(self, car):
        if car.make == "Zzz":
            raise MarketplaceError("unknown")
        return f"https://example.test/{car.make}"


BMW = CarGuess(
    is_car=True, make="BMW", model="3 Serisi", year_min=2019, year_max=2022, confidence=0.93,
    alternatives=[CarCandidate(make="Audi", model="A4"), CarCandidate(make="Zzz")],
)


@pytest.fixture
def env(monkeypatch):
    """Patch every outside dependency; returns a dict tests can tweak."""
    state: dict = {
        "guess": BMW, "usage": None, "settings": Settings(), "llm": None,
        "frames": [b"f1", b"f2"],
    }

    def create_llm(settings, on_usage=None):
        state["used_settings"] = settings
        state["llm"] = FakeLLM(state["guess"], on_usage, state["usage"])
        return state["llm"]

    def extract_frames(video):
        state["video"] = video
        if isinstance(state["frames"], Exception):
            raise state["frames"]
        return state["frames"]

    def load_settings():
        if isinstance(state["settings"], Exception):
            raise state["settings"]
        return state["settings"]

    monkeypatch.setattr(cli, "load_settings", load_settings)
    monkeypatch.setattr(cli, "create_llm", create_llm)
    monkeypatch.setattr(cli, "create_marketplace", lambda settings: FakeMarketplace())
    monkeypatch.setattr(cli, "extract_frames", extract_frames)
    return state


def test_prints_reply(env, capsys):
    assert cli.main(["clip.mp4"]) == 0
    out, err = capsys.readouterr()
    assert out.splitlines()[0] == "BMW 3 Serisi · 2019–2022"
    assert "https://example.test/BMW" in out
    assert "- Audi A4: https://example.test/Audi" in out
    assert "2 kare" in err
    assert env["video"] == Path("clip.mp4")


def test_stats_line_with_cost(env, capsys):
    env["usage"] = Usage(model="m", cost=0.0145)
    cli.main(["clip.mp4"])
    err = capsys.readouterr().err.strip()
    parts = err.split(" · ")
    assert parts[0] == "anthropic/claude-haiku-5.5"
    assert parts[1] == "2 kare"
    assert parts[2].endswith(" sn")
    assert parts[3] == "$0.0145"


def test_stats_line_without_cost(env, capsys):
    cli.main(["clip.mp4"])
    assert "$" not in capsys.readouterr().err


def test_caption_is_passed(env):
    cli.main(["clip.mp4", "--caption", "2020 model"])
    assert env["llm"].calls == [([b"f1", b"f2"], "2020 model")]


def test_caption_file_with_turkish_characters(env, tmp_path):
    path = tmp_path / "caption.txt"
    path.write_bytes("﻿Çok şık, ğüzel İstanbul".encode())
    cli.main(["clip.mp4", "--caption-file", str(path)])
    assert env["llm"].calls[0][1] == "Çok şık, ğüzel İstanbul"


def test_caption_options_are_exclusive(env, tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(["clip.mp4", "--caption", "a", "--caption-file", str(tmp_path / "c.txt")])
    assert exc.value.code == 2


def test_missing_caption_file(env, tmp_path, capsys):
    assert cli.main(["clip.mp4", "--caption-file", str(tmp_path / "none.txt")]) == 1
    assert capsys.readouterr().err.startswith("Hata: ")


def test_caption_file_not_utf8(env, tmp_path, capsys):
    path = tmp_path / "c.txt"
    path.write_bytes(b"\xff\xfe\xfa bad")
    assert cli.main(["clip.mp4", "--caption-file", str(path)]) == 1
    assert capsys.readouterr().err.startswith("Hata: ")


def test_model_override(env, capsys):
    cli.main(["clip.mp4", "--model", "google/gemini-x"])
    assert env["used_settings"].llm_model == "google/gemini-x"
    assert env["settings"].llm_model == "anthropic/claude-haiku-5.5"
    assert capsys.readouterr().err.startswith("google/gemini-x · ")


def test_json_output(env, capsys):
    assert cli.main(["clip.mp4", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["guess"]["make"] == "BMW"
    assert data["guess"]["is_car"] is True
    assert data["url"] == "https://example.test/BMW"
    assert data["alternatives"] == [
        {"car": CarCandidate(make="Audi", model="A4").model_dump(mode="json"),
         "url": "https://example.test/Audi"},
        {"car": CarCandidate(make="Zzz").model_dump(mode="json"), "url": None},
    ]


def test_json_keeps_turkish_characters(env, capsys):
    env["guess"] = CarGuess(is_car=True, make="Citroën", color="Kırmızı", confidence=0.9)
    cli.main(["clip.mp4", "--json"])
    assert "Kırmızı" in capsys.readouterr().out


def test_not_a_car(env, capsys):
    env["guess"] = CarGuess(is_car=False)
    assert cli.main(["clip.mp4"]) == 0
    assert capsys.readouterr().out.strip() == "Burada bir araba bulamadım."


def test_unknown_make(env, capsys):
    env["guess"] = CarGuess(is_car=True, confidence=0.1)
    assert cli.main(["clip.mp4"]) == 0
    assert capsys.readouterr().out.strip() == "Arabayı tanıyamadım."


@pytest.mark.parametrize(
    ("error", "code"),
    [(ConfigError("no key"), 2), (CatalogError("bad catalog"), 2)],
)
def test_config_errors_come_first(env, capsys, error, code):
    env["settings"] = error
    env["frames"] = MediaError("must not be reached")
    assert cli.main(["clip.mp4"]) == code
    err = capsys.readouterr().err
    assert err == f"Hata: {error}\n"


def test_media_error(env, capsys):
    env["frames"] = MediaError("Video not found: clip.mp4")
    assert cli.main(["clip.mp4"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "Hata: Video not found: clip.mp4\n"


def test_llm_error_prints_cost_if_billed(env, capsys):
    env["guess"] = LLMError("bad json")
    env["usage"] = Usage(model="m", cost=0.01)
    assert cli.main(["clip.mp4"]) == 1
    err = capsys.readouterr().err.splitlines()
    assert err[0].endswith("$0.0100")
    assert err[1] == "Hata: bad json"


def test_llm_error_without_usage_prints_only_the_error(env, capsys):
    env["guess"] = LLMError("down")
    assert cli.main(["clip.mp4"]) == 1
    assert capsys.readouterr().err == "Hata: down\n"


def test_secrets_are_never_printed(env, capsys):
    env["settings"] = Settings(openai_compat_api_key="sk-secret-123")
    cli.main(["clip.mp4"])
    captured = capsys.readouterr()
    assert "sk-secret-123" not in captured.out + captured.err
