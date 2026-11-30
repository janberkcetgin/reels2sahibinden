import pytest
from pydantic import ValidationError

from app.marketplaces.catalog import Catalog, CatalogError, load_catalog
from app.schemas import CarCandidate


def entry(name, *aliases, **extra):
    return {"name": name, "aliases": list(aliases), **extra}


def model(name, *aliases, verified=True):
    return entry(name, *aliases, path=name.lower().replace(" ", "-"), verified=verified)


def make(name, *models, aliases=()):
    return entry(name, *aliases, pages={"car": "page"}, models=list(models))


CATALOG = Catalog.model_validate(
    {
        "makes": [
            make("BMW", model("3 Serisi", "320i"), model("M3"), model("X5")),
            make("Audi", model("A3"), model("A4"), model("RS 7")),
            make("Peugeot", model("208"), model("2008"), model("3008")),
            make("Renault", model("Clio"), model("Megane")),
            make("Toyota", model("Corolla")),
            make("Fiat", model("Egea", "Tipo", "Aegea"), model("Egea Cross")),
            make(
                "Mercedes-Benz",
                model("C Serisi", "AMG C 63"),
                model("AMG GT", "AMG GT 63"),
                aliases=["Mercedes", "Mercedes-AMG", "AMG"],
            ),
            make("Land Rover", model("Range Rover Sport"), aliases=["Range Rover"]),
            make("Tofaş", {**model("Sahin"), "name": "Şahin"}),
            make("Tesla", model("Model Y")),
            make("Volkswagen", model("Golf"), model("Passat"), aliases=["VW"]),
            make("Skoda", model("Octavia"), model("Superb")),
        ]
    }
)


def find(make_name, model_name, **fields):
    found = CATALOG.find_make(make_name).find_model(
        CarCandidate(make=make_name, model=model_name, **fields)
    )
    return found and found.name


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("BMW", "BMW"),
        (" bmw ", "BMW"),
        ("VW", "Volkswagen"),
        ("Mercedes", "Mercedes-Benz"),
        ("Mercedes Benz", "Mercedes-Benz"),
        ("Tofas", "Tofaş"),
        ("TOFAŞ", "Tofaş"),
        ("Škoda", "Skoda"),
        ("Volkswagan", "Volkswagen"),
        ("Seat", None),
        ("", None),
        (None, None),
    ],
)
def test_find_make(text, expected):
    found = CATALOG.find_make(text)
    assert (found and found.name) == expected


@pytest.mark.parametrize(
    ("make_name", "text", "expected"),
    [
        ("BMW", "3 Series", "3 Serisi"),
        ("BMW", "3-Series", "3 Serisi"),
        ("BMW", "3 SERİSİ", "3 Serisi"),
        ("BMW", "320i", "3 Serisi"),
        ("BMW", "BMW 3 Series", "3 Serisi"),
        ("BMW", "BMW M3", "M3"),
        ("Mercedes", "C-Class", "C Serisi"),
        ("Mercedes", "C-Klasse", "C Serisi"),
        ("Mercedes", "C Sınıfı", "C Serisi"),
        ("Mercedes", "Mercedes-Benz C-Class", "C Serisi"),
        ("Audi", "RS7", "RS 7"),
        ("Audi", "rs 7 Sportback", "RS 7"),
        ("Peugeot", "208", "208"),
        ("Peugeot", "2008", "2008"),
        ("Renault", "Mégane", "Megane"),
        ("Renault", "Megan", "Megane"),
        ("Renault", "Clio IV", "Clio"),
        ("Toyota", "Corolla Sedan", "Corolla"),
        ("Toyota", "Corola", "Corolla"),
        ("Fiat", "Tipo", "Egea"),
        ("Fiat", "Egea Sedan", "Egea"),
        ("Fiat", "Egea Cross", "Egea Cross"),
        ("Tofaş", "sahin", "Şahin"),
        ("Tofaş", "ŞAHİN", "Şahin"),
        ("VW", "Golf Mk7", "Golf"),
        ("VW", "Golf VII", "Golf"),
        ("VW", "Golf Sports Tourer", "Golf"),
        ("VW", "Pasat", "Passat"),
    ],
)
def test_find_model(make_name, text, expected):
    assert find(make_name, text) == expected


@pytest.mark.parametrize(
    ("make_name", "text"),
    [
        ("Toyota", "Corolla Cross"),
        ("Audi", "A5"),
        ("Peugeot", "308"),
        ("BMW", "X3"),
        ("BMW", "3"),
        ("Tesla", "Model X"),
        ("Tesla", "Model S"),
        ("Renault", "Megane E-Tech"),
        ("Renault", "Megane RS"),
        ("VW", "Passat CC"),
        ("VW", "Passat Tourer"),
        ("BMW", "!!!"),
        ("BMW", None),
    ],
)
def test_other_models_are_not_matched(make_name, text):
    assert find(make_name, text) is None


def test_series_in_the_model_name_is_ignored():
    assert find("BMW", "3 Series G20", series="G20") == "3 Serisi"
    assert find("BMW", "3 Series G20") is None
    assert find("Renault", "Clio V", series="V") == "Clio"
    assert find("Skoda", "Octavia B8", series="B8 facelift") == "Octavia"


@pytest.mark.parametrize(
    ("make_name", "text", "extra"),
    [
        ("Renault", "Megane E-Tech", "E-Tech"),
        ("VW", "Passat CC", "CC"),
        ("Toyota", "Corolla Cross", "Cross"),
        ("Tofaş", "Şahin Kartal", "Kartal"),
    ],
)
@pytest.mark.parametrize("field", ["series", "variant"])
def test_repeated_words_do_not_turn_a_model_into_another(make_name, text, extra, field):
    assert find(make_name, text, **{field: extra}) is None


def test_variant_can_complete_the_model_name():
    assert find("Fiat", "Egea", variant="Cross") == "Egea Cross"
    assert find("Fiat", "Egea", variant="1.4 Fire") == "Egea"
    assert find("Fiat", "Egea", variant="Cross Hybrid") == "Egea Cross"
    assert find("Fiat", "Egea", variant="Hybrid", series="Cross") == "Egea Cross"


def test_the_model_name_itself_is_never_dropped():
    assert find("BMW", "M3", variant="M3") == "M3"
    assert find("BMW", "3 Series", series="3 Series") == "3 Serisi"


@pytest.mark.parametrize(
    ("make_name", "text", "variant", "expected"),
    [
        ("Mercedes-AMG", "GT", None, "AMG GT"),
        ("AMG", "GT", None, "AMG GT"),
        ("Mercedes-AMG", "GT 63", None, "AMG GT"),
        ("Mercedes-AMG", "GT", "63 4MATIC+", "AMG GT"),
        ("Mercedes-AMG", "C 63", None, "C Serisi"),
        ("Mercedes-AMG", "AMG GT", None, "AMG GT"),
        ("Range Rover", "Sport", None, "Range Rover Sport"),
    ],
)
def test_sub_brand_in_the_make_belongs_to_the_model(make_name, text, variant, expected):
    assert find(make_name, text, variant=variant) == expected


def test_sub_brand_does_not_invent_a_model():
    assert find("Mercedes-AMG", "SL") is None
    assert find("VW", "Arteon") is None


def test_ambiguous_misspelling_is_not_matched():
    catalog = Catalog.model_validate({"makes": [make("X", model("Corolla"), model("Corollo"))]})
    assert catalog.makes[0].find_model(CarCandidate(model="Coroll")) is None


@pytest.mark.parametrize(
    "makes",
    [
        [make("BMW"), make("bmw")],
        [make("BMW"), make("Audi", aliases=["B.M.W."])],
        [make("Audi", model("A3"), model("A 3"))],
        [make("Audi", model("A3"), model("A4", "a-3"))],
        [make("Audi", model("!"))],
        [make("Audi", {"name": 208, "path": "x"})],
        [make("Audi", {"name": "A3", "path": "/a3"})],
        [make("Audi", {"name": "A3", "path": "a3?x=1"})],
        [make("Audi", {"name": "A3", "path": "Audi-A3"})],
        [make("Audi", {"name": "A3", "path": "a3", "verifed": True})],
        [{"name": "Audi", "pages": {}}],
        [{"name": "Audi", "pages": {"truck": "audi"}}],
    ],
)
def test_invalid_catalog(makes):
    with pytest.raises(ValidationError):
        Catalog.model_validate({"makes": makes})


def test_repeating_a_name_within_one_entry_is_fine():
    Catalog.model_validate({"makes": [make("Audi", model("RS 7", "RS7"))]})


def test_load_catalog(tmp_path):
    file = tmp_path / "catalog.yaml"
    file.write_text(
        "makes:\n- name: Tofaş\n  pages: {car: tofas}\n"
        '  models:\n  - {name: Şahin, path: tofas-sahin, verified: true}\n',
        encoding="utf-8",
    )
    catalog = load_catalog(file)
    assert catalog.find_make("tofas").models[0].verified


@pytest.mark.parametrize("content", [b"", b"[]", b"makes: [", b"\xff\xfe\xff", b"makes: [{}]"])
def test_load_invalid_catalog(tmp_path, content):
    file = tmp_path / "catalog.yaml"
    file.write_bytes(content)
    with pytest.raises(CatalogError, match="catalog.yaml"):
        load_catalog(file)


def test_load_missing_catalog(tmp_path):
    with pytest.raises(CatalogError, match="nope.yaml"):
        load_catalog(tmp_path / "nope.yaml")
