import pytest

from scripts.fetch_samples import (
    draft_from_caption,
    fetch,
    load_labels,
    parse_urls,
    save_labels,
)

REEL_A = "https://www.instagram.com/reel/AAA-1_x/"
REEL_B = "https://www.instagram.com/reel/BBB/"


def write_urls(samples, *urls):
    (samples / "urls.txt").write_text("\n".join(urls), encoding="utf-8")


def fake_download(captions):
    """Downloader that writes an empty video and records the ids it was asked for."""
    calls = []

    def download(reel, samples_dir):
        calls.append(reel.id)
        (samples_dir / f"{reel.id}.mp4").touch()
        return captions.get(reel.id, "")

    download.calls = calls
    return download


def run(samples, download):
    return fetch(samples, download=download, delay=0)


def test_parse_urls_skips_comments_and_strips_tracking():
    reels = parse_urls(f"# comment\n\n{REEL_A}?hvrq=abc==\n")
    assert [(r.id, r.url) for r in reels] == [("AAA-1_x", REEL_A)]


def test_parse_urls_drops_duplicates():
    assert len(parse_urls(f"{REEL_A}?x=1\n{REEL_A}?x=2\n{REEL_B}")) == 2


@pytest.mark.parametrize("path", ["reel", "reels", "p", "tv"])
def test_parse_urls_instagram_path_variants(path):
    reel = parse_urls(f"https://instagram.com/{path}/XYZ/")[0]
    assert reel.id == "XYZ"


def test_parse_urls_keeps_query_for_other_sites():
    first, second = parse_urls(
        "https://www.youtube.com/watch?v=abc\nhttps://www.youtube.com/watch?v=def"
    )
    assert first.id != second.id
    assert first.url == "https://www.youtube.com/watch?v=abc"


def test_draft_finds_make_and_year():
    draft = draft_from_caption("2021 #BMW 320i M Sport")
    assert (draft["make"], draft["year_min"], draft["year_max"]) == ("BMW", 2021, 2021)
    assert draft["is_car"] is True
    assert draft["model"] is None


@pytest.mark.parametrize("caption", ["FİAT Egea", "FIAT egea", "fiat egea"])
def test_draft_handles_turkish_casing(caption):
    assert draft_from_caption(caption)["make"] == "Fiat"


def test_draft_leaves_ambiguous_fields_empty():
    draft = draft_from_caption("BMW mi Audi mi? 2018 - 2020")
    assert draft["make"] is None
    assert draft["is_car"] is None
    assert draft["year_min"] is None


def test_draft_does_not_match_inside_words_or_numbers():
    draft = draft_from_caption("seating fordable 120205 km")
    assert draft["make"] is None
    assert draft["year_min"] is None


def test_draft_seat_needs_hashtag():
    assert draft_from_caption("Heated seat is great")["make"] is None
    assert draft_from_caption("#seat leon")["make"] == "Seat"


def test_draft_empty_caption():
    assert draft_from_caption("")["make"] is None


def test_fetch_downloads_and_drafts_labels(tmp_path):
    write_urls(tmp_path, REEL_A)
    assert run(tmp_path, fake_download({"AAA-1_x": "Şahin gibi Toyota, 2019"})) == {}
    (label,) = load_labels(tmp_path / "labels.yaml")
    assert label["id"] == "AAA-1_x"
    assert label["file"] == "AAA-1_x.mp4"
    assert label["url"] == REEL_A
    assert label["caption"] == "Şahin gibi Toyota, 2019"
    assert label["verified"] is False
    assert label["label_source"] is None
    assert label["make"] == "Toyota"
    assert "Şahin" in (tmp_path / "labels.yaml").read_text(encoding="utf-8")


def test_urls_file_with_bom(tmp_path):
    (tmp_path / "urls.txt").write_text(f"# comment\n{REEL_A}", encoding="utf-8-sig")
    download = fake_download({})
    assert run(tmp_path, download) == {}
    assert download.calls == ["AAA-1_x"]


def test_second_run_downloads_nothing_and_keeps_edits(tmp_path):
    write_urls(tmp_path, REEL_A)
    download = fake_download({"AAA-1_x": "BMW"})
    run(tmp_path, download)
    labels = load_labels(tmp_path / "labels.yaml")
    labels[0].update(make="Mercedes-Benz", verified=True)
    save_labels(tmp_path / "labels.yaml", labels)

    run(tmp_path, download)

    assert download.calls == ["AAA-1_x"]
    assert load_labels(tmp_path / "labels.yaml") == labels


def test_one_failure_does_not_stop_the_rest(tmp_path):
    write_urls(tmp_path, REEL_A, REEL_B)
    good = fake_download({})

    def download(reel, samples_dir):
        if reel.id == "AAA-1_x":
            raise RuntimeError("login\nrequired")
        return good(reel, samples_dir)

    failures = run(tmp_path, download)

    assert failures == {REEL_A: "login required"}
    assert REEL_A in (tmp_path / "failed.txt").read_text(encoding="utf-8")
    assert [label["id"] for label in load_labels(tmp_path / "labels.yaml")] == ["BBB"]


def test_download_without_a_file_is_a_failure(tmp_path):
    write_urls(tmp_path, REEL_A)
    failures = run(tmp_path, lambda reel, samples_dir: "caption")
    assert "no video file" in failures[REEL_A]
    assert not (tmp_path / "labels.yaml").exists()


def test_stale_failed_list_is_removed(tmp_path):
    write_urls(tmp_path, REEL_A)
    (tmp_path / "failed.txt").write_text("old", encoding="utf-8")
    run(tmp_path, fake_download({}))
    assert not (tmp_path / "failed.txt").exists()


def test_hand_saved_video_for_a_listed_url(tmp_path):
    write_urls(tmp_path, REEL_A)
    (tmp_path / "AAA-1_x.MOV").touch()
    download = fake_download({})
    run(tmp_path, download)
    (label,) = load_labels(tmp_path / "labels.yaml")
    assert download.calls == []
    assert (label["file"], label["url"]) == ("AAA-1_x.MOV", REEL_A)


def test_hand_saved_video_without_a_url(tmp_path):
    write_urls(tmp_path)
    (tmp_path / "sokakta çektim.mp4").touch()
    run(tmp_path, fake_download({}))
    (label,) = load_labels(tmp_path / "labels.yaml")
    assert (label["id"], label["url"], label["verified"]) == ("sokakta çektim", None, False)


def test_labels_file_must_be_a_list(tmp_path):
    (tmp_path / "labels.yaml").write_text("a: 1", encoding="utf-8")
    with pytest.raises(ValueError, match="list"):
        load_labels(tmp_path / "labels.yaml")
