"""Build the Marketplace chosen in the settings."""

from app.config import ConfigError, Settings
from app.marketplaces.base import Marketplace
from app.marketplaces.sahibinden import SahibindenMarketplace


def create_marketplace(settings: Settings) -> Marketplace:
    """Return the configured listing site. Raises ConfigError if it cannot be used."""
    if settings.marketplace == "sahibinden":
        return SahibindenMarketplace()
    raise ConfigError(f"Unknown MARKETPLACE: {settings.marketplace!r}")
