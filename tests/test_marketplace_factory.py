import pytest

from app.config import ConfigError, settings_from
from app.marketplaces.factory import create_marketplace


def test_sahibinden_is_the_default():
    assert create_marketplace(settings_from({})).name == "sahibinden"


@pytest.mark.parametrize("site", ["otherSite", "nope"])
def test_unavailable_marketplace(site):
    with pytest.raises(ConfigError, match=site):
        create_marketplace(settings_from({"MARKETPLACE": site}))
