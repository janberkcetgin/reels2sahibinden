import math

import pytest

from app.config import ConfigError, settings_from
from app.llm.factory import create_llm
from app.llm.openai_compat import OpenAICompatLLM


def test_openai_compat():
    llm = create_llm(settings_from({"OPENAI_COMPAT_API_KEY": "sk-x"}))
    assert isinstance(llm, OpenAICompatLLM)


def test_missing_key():
    with pytest.raises(ConfigError, match="OPENAI_COMPAT_API_KEY"):
        create_llm(settings_from({}))


def test_non_ascii_key():
    with pytest.raises(ConfigError, match="invalid characters") as error:
        create_llm(settings_from({"OPENAI_COMPAT_API_KEY": "sk-ş"}))
    assert "sk-ş" not in str(error.value)


@pytest.mark.parametrize("provider", ["anthropic", "nope"])
def test_unavailable_provider(provider):
    settings = settings_from({"LLM_PROVIDER": provider, "OPENAI_COMPAT_API_KEY": "sk-x"})
    with pytest.raises(ConfigError, match=provider):
        create_llm(settings)


def test_max_seconds_is_passed_on():
    settings = settings_from({"OPENAI_COMPAT_API_KEY": "sk-x"})
    assert create_llm(settings)._max_seconds == math.inf  # scripts wait as long as it takes
    assert create_llm(settings, max_seconds=12.5)._max_seconds == 12.5
