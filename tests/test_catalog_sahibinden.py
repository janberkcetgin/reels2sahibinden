"""Checks on the real catalog file (no network)."""

from pathlib import Path

import pytest
import yaml

from app.marketplaces.catalog import load_catalog
from app.marketplaces.sahibinden import CATALOG_FILE, SahibindenMarketplace
from app.schemas import CarGuess

EVAL_CARS = yaml.safe_load(
    (Path(__file__).parents[1] / "data" / "eval_cars.yaml").read_text(encoding="utf-8")
)
REEL_CARS = [
    {"make": "BMW", "model": "M3"},
    {"make": "Audi", "model": "RS7"},
    {"make": "Audi", "model": "A4"},
    {"make": "Mercedes-Benz", "model": "G63 AMG"},
    {"make": "Ferrari", "model": "SF90"},
    {"make": "Mercedes-AMG", "model": "GT"},
    {"make": "Mercedes-Benz", "model": "AMG GT 4-Door"},
    {"make": "Mercedes-Benz", "model": "C"},
    {"make": "Nissan", "model": "Rogue Sport"},
    {"make": "Toyota", "model": "GR Supra"},
    {"make": "Nissan", "model": "GT-R"},
    {"make": "Volkswagen", "model": "Beetle"},
    {"make": "Renault", "model": "12"},
    {"make": "Suzuki", "model": "Jimny"},
    {"make": "Omoda", "model": "5"},
]
CATALOG = load_catalog(CATALOG_FILE)
SITE = SahibindenMarketplace(CATALOG)


def car_id(car):
    return f"{car['make']} {car['model']}"


@pytest.mark.parametrize("car", EVAL_CARS + REEL_CARS, ids=car_id)
def test_test_set_cars_are_in_the_catalog(car):
    guess = CarGuess(is_car=True, make=car["make"], model=car["model"])
    assert CATALOG.find_make(car["make"]).find_model(guess) is not None
    assert SITE.search_url(guess).startswith("https://www.sahibinden.com/")


@pytest.mark.parametrize(
    ("make", "model", "variant"),
    [
        ("Mercedes-AMG", "GT", "63 4MATIC+"),
        ("Mercedes-AMG", "GT 63 S", None),
        ("AMG", "GT", None),
        ("Mercedes-Benz", "AMG GT", "Black Series"),
        ("Mercedes-Benz", "AMG GT 63 S E Performance", None),
    ],
)
def test_amg_gt_links_its_own_page(make, model, variant):
    guess = CarGuess(is_car=True, make=make, model=model, variant=variant)
    assert SITE.search_url(guess) == "https://www.sahibinden.com/mercedes-benz-amg-gt"


@pytest.mark.parametrize(
    ("make", "model", "path"),
    [
        ("Hyundai", "i20 N", "hyundai-i20-n"),
        ("Hyundai", "i20", "hyundai-i20"),
        ("Peugeot", "e-208", "peugeot-e-208"),
        ("Peugeot", "208", "peugeot-208"),
        ("Dacia", "Logan MCV", "dacia-logan"),
        ("Chery", "Tiggo 8 Pro Max", "arazi-suv-pickup-chery-tiggo-8-pro-max"),
        ("Renault", "Megane E-Tech", "renault-megane-e-tech"),
        ("Renault", "Megane", "renault-megane"),
        ("Volkswagen", "Passat CC", "volkswagen-vw-cc"),
        ("Volkswagen", "e-Up", "volkswagen-up-club"),
        ("Mercedes-Benz", "V-Class", "minivan-panelvan-mercedes-benz-v-class"),
        ("Mercedes-Benz", "Sprinter", "ticari-araclar-minibus-midibus-mercedes-benz-sprinter"),
        ("BMW", "Z3", "bmw-z-serisi-z3"),
        ("Nissan", "370Z", "nissan-370-z"),
        ("Cadillac", "Escalade", "arazi-suv-pickup-cadillac-escalade"),
        ("Cadillac", "CTS-V", "cadillac-cts"),
        ("Cadillac", "Coupe DeVille", "cadillac-deville"),
    ],
)
def test_close_names_link_their_own_page(make, model, path):
    guess = CarGuess(is_car=True, make=make, model=model)
    assert SITE.search_url(guess) == f"https://www.sahibinden.com/{path}"


def test_every_path_belongs_to_one_model():
    paths = [model.path for make in CATALOG.makes for model in make.models]
    assert len(paths) == len(set(paths))


def test_every_model_path_is_below_a_page_of_its_make():
    for make in CATALOG.makes:
        for model in make.models:
            if model.verified:
                assert any(model.path.startswith(page + "-") for page in make.pages.values()), (
                    model.path
                )
