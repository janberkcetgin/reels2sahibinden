"""Real, billed request. Run with: pytest -m live"""

import pytest

from app.config import load_settings
from app.llm.factory import create_llm


@pytest.mark.live
def test_caption_only_request():
    usages = []
    llm = create_llm(load_settings(), usages.append)
    guess = llm.identify_car([], "Satılık 2019 Fiat Egea 1.3 Multijet")
    assert guess.is_car
    assert (guess.make, guess.model) == ("Fiat", "Egea")
    assert usages[0].input_tokens > 0
