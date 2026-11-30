import os

import pytest
from pydantic import ValidationError

from app.config import ROOT, ConfigError, Settings, load_settings, settings_from

NAMES = [name.upper() for name in Settings.model_fields] + ["FFMPEG_BIN_DIR"]
INSTAGRAM_SECRETS = ["ig_access_token", "ig_verify_token", "meta_app_secret"]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    # setenv first, so monkeypatch also removes what load_dotenv adds during the test.
    for name in NAMES:
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def test_defaults():
    settings = settings_from({})
    assert settings.llm_provider == "openai_compat"
    assert settings.llm_model == "anthropic/claude-haiku-5.5"
    assert settings.llm_reasoning_effort == "low"
    assert settings.openai_compat_base_url == "https://openrouter.ai/api/v1"
    assert settings.openai_compat_api_key is None
    assert settings.marketplace == "sahibinden"
    for name in INSTAGRAM_SECRETS:
        assert getattr(settings, name) is None


def test_values_are_stripped_and_blank_keeps_default():
    settings = settings_from({"LLM_MODEL": " a/b ", "LLM_PROVIDER": " "})
    assert settings.llm_model == "a/b"
    assert settings.llm_provider == "openai_compat"


def test_blank_reasoning_effort_means_do_not_send():
    assert settings_from({"LLM_REASONING_EFFORT": ""}).llm_reasoning_effort is None
    assert settings_from({"LLM_REASONING_EFFORT": "high"}).llm_reasoning_effort == "high"


def test_settings_are_frozen():
    with pytest.raises(ValidationError):
        settings_from({}).llm_model = "x"


def test_api_key_is_hidden_in_repr():
    settings = settings_from({"OPENAI_COMPAT_API_KEY": "sk-secret"})
    assert settings.openai_compat_api_key.get_secret_value() == "sk-secret"
    assert "sk-secret" not in repr(settings) + str(settings)


@pytest.mark.parametrize("name", INSTAGRAM_SECRETS)
def test_instagram_secrets_are_hidden_in_repr(name):
    settings = settings_from({name.upper(): "ig-secret"})
    assert getattr(settings, name).get_secret_value() == "ig-secret"
    assert "ig-secret" not in repr(settings) + str(settings)


def test_env_file_with_inline_comments(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "LLM_MODEL=a/b        # yorum\n"
        "OPENAI_COMPAT_API_KEY=sk-x\n"
        "FFMPEG_BIN_DIR=                   # ffmpeg klasörü\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file)
    assert settings.llm_model == "a/b"
    assert settings.openai_compat_api_key.get_secret_value() == "sk-x"
    assert os.environ["FFMPEG_BIN_DIR"] == ""


def test_real_environment_wins_over_env_file(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("LLM_MODEL=from/file\n", encoding="utf-8")
    monkeypatch.setenv("LLM_MODEL", "from/env")
    assert load_settings(env_file).llm_model == "from/env"


def test_missing_env_file_is_fine(tmp_path):
    assert load_settings(tmp_path / "nope").llm_provider == "openai_compat"


def test_reel_download_senders():
    assert settings_from({}).reel_download_senders == frozenset()
    env = {"REEL_DOWNLOAD_SENDERS": " 12, 34,,12 "}
    assert settings_from(env).reel_download_senders == {"12", "34"}


def test_reel_download_for_everyone():
    assert not settings_from({}).reel_download_everyone
    assert not settings_from({"REEL_DOWNLOAD_SENDERS": "12"}).reel_download_everyone
    settings = settings_from({"REEL_DOWNLOAD_SENDERS": " * "})
    assert settings.reel_download_everyone
    assert settings.reel_download_senders == frozenset()


def test_everyone_cannot_be_set_on_its_own():
    assert not settings_from({"REEL_DOWNLOAD_EVERYONE": "true"}).reel_download_everyone


@pytest.mark.parametrize("text", ["@me", "12;34", "1.5", "١٢", "*,123", "**", "12,*"])
def test_bad_reel_download_senders(text):
    with pytest.raises(ConfigError):
        settings_from({"REEL_DOWNLOAD_SENDERS": text})


def test_state_file():
    assert settings_from({}).state_file == ROOT / "state.sqlite"
    assert settings_from({"STATE_FILE": "x.sqlite"}).state_file == ROOT / "x.sqlite"
    absolute = ROOT.parent / "y.sqlite"
    assert settings_from({"STATE_FILE": str(absolute)}).state_file == absolute


def test_server_address():
    settings = settings_from({})
    assert (settings.host, settings.port) == ("127.0.0.1", 8000)
    settings = settings_from({"HOST": "0.0.0.0", "PORT": " 5123 "})
    assert (settings.host, settings.port) == ("0.0.0.0", 5123)


@pytest.mark.parametrize("text", ["abc", "0", "65536", "-1", "80.5", "٨٠"])
def test_bad_port(text):
    with pytest.raises(ConfigError):
        settings_from({"PORT": text})
