"""Interface every listing-site adapter implements."""

from typing import Protocol

from app.schemas import CarGuess


class MarketplaceError(Exception):
    """The adapter could not handle the given car."""


class Marketplace(Protocol):
    name: str

    def normalize(self, car: CarGuess) -> CarGuess:
        """Map free-text make/model/series onto the site's catalog."""
        ...

    def links_model(self, car: CarGuess) -> bool:
        """True if search_url(car) leads to the model's own page, not a broader one."""
        ...

    def search_url(self, car: CarGuess) -> str:
        """Build a filtered search link. Never fetches the site.

        Raises MarketplaceError if no link can be built.
        """
        ...
