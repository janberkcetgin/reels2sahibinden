import time
from pathlib import Path

import pytest

from app import bot as bot_module
from app.bot import (
    BAD_FILE,
    BUSY,
    CANNOT_OPEN,
    CAPTION_NOT_ENOUGH,
    FAILED,
    HELP,
    HELP_WINDOW_S,
    POST_NOT_ENOUGH,
    REEL_TOO_LARGE,
    SLOW,
    TIMED_OUT,
    TOO_LARGE,
    TOO_MANY,
    VIDEO_START_MAX_S,
    Bot,
)
from app.inbox import Refusal
from app.instagram.api import InstagramError
from app.instagram.attachments import AttachmentError, AttachmentTooLarge
from app.instagram.webhook import IncomingMessage, MessageKind
from app.llm.base import LLMError, LLMTimeout
from app.marketplaces.base import MarketplaceError
from app.media import FileKind, MediaError
from app.reel_download import ReelDownloadError, ReelTooLarge
from app.reply import DISCLAIMER, NOT_A_CAR
from app.schemas import CarCandidate, CarGuess
from app.state import State

SENDER = "1000000000000001"
REEL_URL = "https://www.instagram.com/reel/AAAAAAAAAAA/"

EGEA = CarGuess(is_car=True, make="Fiat", model="Egea", confidence=0.9)
MAYBE_EGEA = EGEA.model_copy(update={"confidence": 0.45})
CLIO = CarGuess(is_car=True, make="Renault", model="Clio", confidence=0.9)
NO_CAR = CarGuess(is_car=False)
UNSURE = CarGuess(
    is_car=True, make="Dacia", model="Logan", confidence=0.6,
    alternatives=[
        CarCandidate(make="Dacia", model="Sandero", confidence=0.2),
        CarCandidate(make="Renault", model="Taliant", confidence=0.1),
    ],
)  # fmt: skip


class FakeLLM:
    """Separate answers for the caption alone and for frames."""

    def __init__(self, caption=None, frames=None):
        self.answers = {False: caption, True: frames}
        self.calls = []

    def identify_car(self, frames, caption):
        self.calls.append((frames, caption))
        answer = self.answers[bool(frames)]
        if isinstance(answer, Exception):
            raise answer
        assert answer is not None, "unexpected request"
        return answer


class FakeMarketplace:
    name = "fake"

    def normalize(self, car):
        return car

    def links_model(self, car):
        return True

    def search_url(self, car):
        if not car.make:
            raise MarketplaceError("unknown")
        return f"https://example.test/{car.make}/{car.model}"


class FakeMessenger:
    def __init__(self, typing_error=None, send_error=None):
        self.typing_error, self.send_error = typing_error, send_error
        self.texts, self.buttons = [], []
        self.typing = 0

    def send_text(self, message, text, quick_replies=()):
        if self.send_error:
            raise self.send_error
        self.texts.append(text)
        self.buttons.append(list(quick_replies))

    def send_typing(self, message):
        self.typing += 1
        if self.typing_error:
            raise self.typing_error


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Setup:
    def __init__(
        self, llm, senders=(SENDER,), reel_error=None, upload_error=None, state=None,
        slow_after_s=20.0, everyone=False, **messenger,
    ):  # fmt: skip
        self.llm = llm
        self.clock = Clock()
        self.state = state or State(Path(":memory:"))
        self.messenger = FakeMessenger(**messenger)
        self.reel_urls, self.folders = [], []
        self.reel_error, self.upload_error = reel_error, upload_error
        self.bot = Bot(
            llm=llm,
            marketplace=FakeMarketplace(),
            messenger=self.messenger,
            state=self.state,
            download_reel=self.download_reel,
            download_attachment=self.download_attachment,
            reel_senders=senders,
            reel_everyone=everyone,
            clock=self.clock,
            slow_after_s=slow_after_s,
        )

    def download_reel(self, url, folder):
        self.reel_urls.append(url)
        self.folders.append(folder)
        if self.reel_error:
            raise self.reel_error
        file = folder / "reel.mp4"
        file.write_bytes(b"video")
        return file

    def download_attachment(self, url, target: Path):
        self.folders.append(target.parent)
        if self.upload_error:
            raise self.upload_error
        target.write_bytes(b"upload")

    def reel(self, caption="açıklama", url=REEL_URL, sender=SENDER):
        return self.send(MessageKind.REEL, caption, url, sender)

    def send(self, kind, caption="", url="https://x.fbsbx.com/a", sender=SENDER, text=""):
        """The bot's last answer to this message, or None if it said nothing."""
        before = len(self.messenger.texts)
        self.bot.handle(
            IncomingMessage(
                mid="m", account_id="9", sender_id=sender, kind=kind, caption=caption, url=url,
                text=text,
            )
        )  # fmt: skip
        return self.messenger.texts[-1] if len(self.messenger.texts) > before else None

    def post(self, caption="açıklama", url="https://lookaside.fbsbx.com/p", sender=SENDER):
        return self.send(MessageKind.POST, caption, url, sender)

    def text(self, text, sender=SENDER):
        return self.send(MessageKind.TEXT, text=text, sender=sender)


@pytest.fixture(autouse=True)
def fake_media(monkeypatch):
    monkeypatch.setattr(bot_module, "extract_frames", lambda video, max_seconds: [b"f1", b"f2"])
    monkeypatch.setattr(bot_module, "image_frame", lambda image: b"photo")
    monkeypatch.setattr(bot_module, "probe_duration", lambda path: 9.0)
    monkeypatch.setattr(bot_module, "sniff_kind", lambda path: FileKind.IMAGE)


def test_a_sure_caption_is_enough():
    setup = Setup(FakeLLM(caption=EGEA))
    text = setup.reel()
    assert "https://example.test/Fiat/Egea" in text and text.endswith(DISCLAIMER)
    assert setup.llm.calls == [([], "açıklama")]
    assert setup.reel_urls == []
    assert setup.messenger.typing == 1


def test_an_unsure_caption_leads_to_the_video():
    setup = Setup(FakeLLM(caption=MAYBE_EGEA, frames=CLIO))
    assert "Renault Clio" in setup.reel()
    assert setup.llm.calls[-1] == ([b"f1", b"f2"], "açıklama")
    assert setup.reel_urls == [REEL_URL]
    assert not setup.folders[0].exists()


def test_the_threshold_is_inclusive():
    guess = EGEA.model_copy(update={"confidence": bot_module.CAPTION_MIN_CONFIDENCE})
    setup = Setup(FakeLLM(caption=guess))
    setup.reel()
    assert setup.reel_urls == []


def test_a_caption_without_a_model_leads_to_the_video():
    setup = Setup(FakeLLM(caption=EGEA.model_copy(update={"model": None}), frames=CLIO))
    assert "Clio" in setup.reel()


def test_no_car_in_the_caption_alone_is_not_trusted():
    setup = Setup(FakeLLM(caption=NO_CAR, frames=CLIO))
    assert "Clio" in setup.reel()


def test_empty_caption_goes_straight_to_the_video():
    setup = Setup(FakeLLM(frames=NO_CAR))
    assert setup.reel(caption="  \n").startswith(NOT_A_CAR)
    assert len(setup.llm.calls) == 1


@pytest.mark.parametrize("senders", [(), ("2",)])
def test_video_is_fetched_only_for_listed_senders(senders):
    setup = Setup(FakeLLM(caption=NO_CAR), senders=senders)
    assert setup.reel() == CAPTION_NOT_ENOUGH
    assert setup.reel_urls == []


def test_video_is_fetched_for_everyone_when_open():
    setup = Setup(FakeLLM(caption=NO_CAR, frames=CLIO), senders=(), everyone=True)
    assert "Clio" in setup.reel()
    assert len(setup.reel_urls) == 1


def test_unsure_guess_is_shown_when_there_is_no_video():
    setup = Setup(FakeLLM(caption=MAYBE_EGEA), senders=())
    text = setup.reel()
    assert text.startswith("Emin değilim, açıklamaya göre galiba: Fiat Egea")
    assert "%" not in text


@pytest.mark.parametrize(
    "error", [ReelDownloadError("blocked"), MediaError("bad"), OSError("disk")]
)
def test_blocked_video(error):
    setup = Setup(FakeLLM(caption=NO_CAR), reel_error=error)
    assert setup.reel() == CAPTION_NOT_ENOUGH
    assert not setup.folders[0].exists()


def test_too_long_reel():
    setup = Setup(FakeLLM(caption=NO_CAR), reel_error=ReelTooLarge("Video is too long"))
    assert setup.reel() == REEL_TOO_LARGE
    setup = Setup(FakeLLM(caption=MAYBE_EGEA), reel_error=ReelTooLarge("x"))
    assert "Fiat Egea" in setup.reel()  # the caption's guess is still worth showing


def test_missing_link():
    setup = Setup(FakeLLM(caption=NO_CAR))
    assert setup.reel(url="") == CAPTION_NOT_ENOUGH


def test_caption_error_is_made_up_for_by_the_video():
    setup = Setup(FakeLLM(caption=LLMError("x"), frames=CLIO))
    assert "Clio" in setup.reel()


def test_video_error_falls_back_to_the_caption():
    setup = Setup(FakeLLM(caption=MAYBE_EGEA, frames=LLMError("x")))
    assert "Fiat Egea" in setup.reel()


def test_both_requests_fail():
    setup = Setup(FakeLLM(caption=LLMError("x"), frames=LLMError("y")))
    assert setup.reel() == FAILED
    setup = Setup(FakeLLM(caption=LLMError("x")), senders=())
    assert setup.reel() == FAILED


def test_photo():
    setup = Setup(FakeLLM(frames=CLIO))
    assert "Clio" in setup.send(MessageKind.IMAGE)
    assert setup.llm.calls == [([b"photo"], "")]
    assert not setup.folders[0].exists()


def test_video_upload(monkeypatch):
    monkeypatch.setattr(bot_module, "sniff_kind", lambda path: FileKind.VIDEO)
    setup = Setup(FakeLLM(frames=CLIO), senders=())  # uploads are for everyone
    assert "Clio" in setup.send(MessageKind.VIDEO)
    assert setup.llm.calls == [([b"f1", b"f2"], "")]


def test_unreadable_upload(monkeypatch):
    setup = Setup(FakeLLM(), upload_error=AttachmentError("x"))
    assert setup.send(MessageKind.IMAGE) == BAD_FILE

    def refuse(path):
        raise MediaError("playlist")

    monkeypatch.setattr(bot_module, "sniff_kind", refuse)
    setup = Setup(FakeLLM())
    assert setup.send(MessageKind.IMAGE) == BAD_FILE


def test_too_long_upload(monkeypatch):
    monkeypatch.setattr(bot_module, "sniff_kind", lambda path: FileKind.VIDEO)
    monkeypatch.setattr(bot_module, "probe_duration", lambda path: 181.0)
    assert Setup(FakeLLM()).send(MessageKind.VIDEO) == TOO_LARGE


def test_too_large_upload():
    setup = Setup(FakeLLM(), upload_error=AttachmentTooLarge("x"))
    assert setup.send(MessageKind.VIDEO) == TOO_LARGE


@pytest.mark.parametrize("senders", [(SENDER,), ()])  # the image is for everyone
def test_post_uses_image_and_caption_in_one_call(senders):
    setup = Setup(FakeLLM(frames=CLIO), senders=senders)
    assert "Renault Clio" in setup.post()
    assert setup.llm.calls == [([b"photo"], "açıklama")]
    assert setup.reel_urls == []
    assert not setup.folders[0].exists()


def test_video_post(monkeypatch):
    monkeypatch.setattr(bot_module, "sniff_kind", lambda path: FileKind.VIDEO)
    setup = Setup(FakeLLM(frames=CLIO))
    assert "Clio" in setup.post()
    assert setup.llm.calls == [([b"f1", b"f2"], "açıklama")]


def test_post_without_caption_goes_straight_to_the_image():
    setup = Setup(FakeLLM(frames=CLIO))
    assert "Clio" in setup.post(caption="")
    assert setup.llm.calls == [([b"photo"], "")]


@pytest.mark.parametrize(
    "error", [AttachmentError("x"), AttachmentTooLarge("x"), MediaError("x"), OSError("x")]
)
def test_post_image_not_available_falls_back_to_caption(error):
    setup = Setup(FakeLLM(caption=EGEA), upload_error=error)
    assert setup.post().startswith("Açıklamaya göre: Fiat Egea")
    setup = Setup(FakeLLM(caption=MAYBE_EGEA), upload_error=error)
    assert setup.post().startswith("Emin değilim, açıklamaya göre galiba: Fiat Egea")
    setup = Setup(FakeLLM(caption=NO_CAR), upload_error=error)
    assert setup.post() == POST_NOT_ENOUGH


def test_too_long_video_post(monkeypatch):
    monkeypatch.setattr(bot_module, "sniff_kind", lambda path: FileKind.VIDEO)
    monkeypatch.setattr(bot_module, "probe_duration", lambda path: 181.0)
    assert Setup(FakeLLM(caption=NO_CAR)).post() == POST_NOT_ENOUGH


def test_post_without_image_address():
    setup = Setup(FakeLLM(caption=NO_CAR))
    assert setup.post(url="") == POST_NOT_ENOUGH
    assert setup.folders == []
    setup = Setup(FakeLLM(caption=EGEA))
    assert setup.post(url="").startswith("Açıklamaya göre: Fiat Egea")


def test_post_llm_error_returns_failed():
    setup = Setup(FakeLLM(frames=LLMError("x")))
    assert setup.post() == FAILED
    setup = Setup(FakeLLM(caption=LLMError("x")), upload_error=AttachmentError("x"))
    assert setup.post() == FAILED


def test_post_replaces_old_choices():
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    setup.post()
    assert setup.text("1") != HELP  # new choices replaced old ones
    setup = Setup(FakeLLM(frames=CLIO))
    setup.post()
    assert setup.text("1") == HELP


def test_post_log_has_no_private_data(caplog):
    caplog.set_level("DEBUG")
    private = "GİZLİ-AÇIKLAMA"
    Setup(FakeLLM(frames=CLIO)).post(caption=private)
    Setup(FakeLLM(caption=NO_CAR), upload_error=OSError(private)).post(caption=private)
    assert "ig_post answered: image" in caplog.text
    for text in (private, SENDER, "fbsbx", "Clio", "example.test"):
        assert text not in caplog.text


def test_unexpected_error_gets_an_apology():
    assert Setup(FakeLLM(caption=RuntimeError("bug"))).reel() == FAILED


def test_typing_and_sending_may_fail(caplog):
    setup = Setup(FakeLLM(caption=EGEA), typing_error=InstagramError("x"))
    assert "Egea" in setup.reel()
    setup = Setup(FakeLLM(caption=EGEA), send_error=InstagramError("kod 10"))
    setup.reel()
    assert "reply not sent: kod 10" in caplog.text


def test_llm_timeout():
    assert Setup(FakeLLM(caption=LLMTimeout("x")), senders=()).reel() == TIMED_OUT
    assert Setup(FakeLLM(frames=LLMTimeout("x"))).send(MessageKind.IMAGE) == TIMED_OUT


def test_video_is_not_tried_when_it_is_late():
    setup = Setup(FakeLLM(caption=MAYBE_EGEA, frames=CLIO))
    identify = setup.llm.identify_car

    def slow(frames, caption):
        setup.clock.now += VIDEO_START_MAX_S
        return identify(frames, caption)

    setup.llm.identify_car = slow
    assert "Egea" in setup.reel()
    assert setup.reel_urls == []


def test_slow_answer_is_announced_once():
    setup = Setup(FakeLLM(caption=EGEA), slow_after_s=0.01)
    identify = setup.llm.identify_car

    def slow(frames, caption):
        time.sleep(0.3)
        return identify(frames, caption)

    setup.llm.identify_car = slow
    setup.reel()
    assert setup.messenger.texts[0] == SLOW
    assert len(setup.messenger.texts) == 2 and "Egea" in setup.messenger.texts[1]


def test_fast_answer_is_not_announced():
    setup = Setup(FakeLLM(caption=EGEA), slow_after_s=0.5)
    setup.reel()
    time.sleep(0.7)
    assert SLOW not in setup.messenger.texts


def test_choice():
    setup = Setup(FakeLLM(frames=UNSURE))
    assert "1) Dacia Sandero\n2) Renault Taliant" in setup.send(MessageKind.IMAGE)
    assert setup.messenger.buttons == [["1", "2"]]
    assert setup.text("2").startswith("Renault Taliant\nhttps://example.test/Renault/Taliant")
    assert setup.text(" 1 ".strip()).startswith("Dacia Sandero\n")  # another one is fine too
    assert setup.messenger.buttons[1:] == [[], []]
    assert setup.messenger.typing == 1  # only for the photo
    assert len(setup.llm.calls) == 1


@pytest.mark.parametrize("text", ["2", "2)", "2.", "2\ufe0f\u20e3"])
def test_ways_to_write_a_number(text):
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    assert setup.text(text).startswith("Renault Taliant")


@pytest.mark.parametrize("text", ["merhaba", "12", "0", "2 tane", "²", "٢", "egea 2"])
def test_other_texts_get_help(text):
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    assert setup.text(text) == HELP


def test_number_out_of_range():
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    assert setup.text("3") == "1 ile 2 arasında bir numara yazar mısın?"


def test_choices_belong_to_one_sender():
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    assert setup.text("1", sender="2") == HELP


@pytest.mark.parametrize("answer", [CLIO, NO_CAR, LLMError("x")])
def test_a_new_answer_replaces_the_choices(answer):
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    setup.llm.answers[True] = answer
    setup.send(MessageKind.IMAGE)
    assert setup.text("1") == HELP


def test_choices_survive_a_restart(tmp_path):
    state = State(tmp_path / "s.sqlite")
    Setup(FakeLLM(frames=UNSURE), state=state).send(MessageKind.IMAGE)
    state.close()
    state = State(tmp_path / "s.sqlite")
    assert Setup(FakeLLM(), state=state).text("1").startswith("Dacia Sandero")
    state.close()


def test_help_is_not_repeated_at_once():
    setup = Setup(FakeLLM())
    assert setup.text("merhaba") == HELP
    assert setup.text("orada mısın") is None
    assert setup.text("merhaba", sender="2") == HELP
    assert setup.send(MessageKind.OTHER) == CANNOT_OPEN
    assert setup.send(MessageKind.OTHER) is None
    setup.clock.now = HELP_WINDOW_S
    assert setup.text("merhaba") == HELP


def test_refusals():
    setup = Setup(FakeLLM())
    message = IncomingMessage(mid="m", account_id="9", sender_id="1", kind=MessageKind.REEL)
    setup.bot.refuse(message, Refusal.BUSY)
    setup.bot.refuse(message, Refusal.TOO_MANY)
    assert setup.messenger.texts == [BUSY, TOO_MANY]
    Setup(FakeLLM(), send_error=InstagramError("x")).bot.refuse(message, Refusal.BUSY)


def test_log_has_no_private_data(caplog):
    caplog.set_level("DEBUG")
    private = "GİZLİ-AÇIKLAMA"
    Setup(FakeLLM(caption=MAYBE_EGEA, frames=CLIO)).reel(caption=private)
    Setup(FakeLLM(caption=NO_CAR), reel_error=OSError("C:/Users/x")).reel(caption=private)
    Setup(FakeLLM(caption=RuntimeError(private))).reel(caption=private)
    error = LLMError(f"LLM provider error 400: {private}")
    Setup(FakeLLM(caption=error, frames=error)).reel(caption=private)
    setup = Setup(FakeLLM(frames=UNSURE))
    setup.send(MessageKind.IMAGE)
    setup.text("1")
    setup.text(private)
    assert "text answered: choice" in caplog.text and "text answered: help" in caplog.text
    assert "answered: video" in caplog.text
    for text in (private, SENDER, "instagram.com", "C:/Users", "Sandero", "example.test"):
        assert text not in caplog.text
