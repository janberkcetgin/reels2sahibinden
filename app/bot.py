"""Answer one DM: the caption first, the video only if that is not enough."""

import logging
import re
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.inbox import Refusal
from app.instagram.api import InstagramError
from app.instagram.attachments import AttachmentError, AttachmentTooLarge
from app.instagram.webhook import IncomingMessage, MessageKind
from app.llm.base import LLMError, LLMTimeout, VisionLLM
from app.marketplaces.base import Marketplace
from app.media import (
    FileKind,
    MediaError,
    extract_frames,
    image_frame,
    probe_duration,
    sniff_kind,
)
from app.pipeline import ReelResult, find_car, is_confident_match
from app.reel_download import MAX_DURATION_S, ReelDownloadError, ReelTooLarge
from app.reply import Source, format_choice, format_dm
from app.state import Choice, State
from app.throttle import Throttle

# Chosen with scripts/measure_caption.py; see PLAN.md "2b sonucu".
CAPTION_MIN_CONFIDENCE = 0.7

HELP = (
    "Bana bir araba reeli, gönderisi, fotoğrafı ya da videosu gönder; "
    "arabayı bulup ilan linkini yazayım."
)
CANNOT_OPEN = (
    "Bunu açamıyorum. Bana bir araba reeli, gönderisi, fotoğrafı ya da videosu gönder."
)
CAPTION_NOT_ENOUGH = "Açıklamadan arabayı çıkaramadım, videoya da ulaşamadım."
POST_NOT_ENOUGH = "Açıklamadan arabayı çıkaramadım, görsele de ulaşamadım."
REEL_TOO_LARGE = (
    "Açıklamadan arabayı çıkaramadım, video da çok uzun ya da büyük. "
    "En çok 3 dakika ve 50 MB olabilir."
)
BAD_FILE = "Gönderdiğin dosyayı açamadım. Tekrar gönderir misin?"
TOO_LARGE = "Dosya çok büyük ya da uzun. En çok 3 dakika ve 50 MB olabilir."
TIMED_OUT = "Cevap bulmak çok uzun sürdü. Biraz sonra tekrar gönderir misin?"
FAILED = "Bir sorun oluştu, şu an cevap veremiyorum. Biraz sonra tekrar dener misin?"
SLOW = "Biraz uzun sürüyor, hâlâ bakıyorum."
BUSY = "Şu an çok yoğunum. Biraz sonra tekrar gönderir misin?"
TOO_MANY = "Kısa sürede çok mesaj gönderdin. On dakika kadar sonra tekrar dener misin?"

LLM_MAX_S = 30.0  # one request with its retries; main.py passes it to the LLM
FRAMES_MAX_S = 20.0
VIDEO_START_MAX_S = 30.0  # later than this, the video or post image is not tried any more
SLOW_AFTER_S = 20.0
TYPING_WAIT_S = 3.0
HELP_WINDOW_S = 600.0

# "2", "2)", "2." and the keycap emoji
NUMBER = re.compile(r"([1-9])[).️⃣]*")

log = logging.getLogger(__name__)


class VideoTooLong(MediaError):
    pass


class Messenger(Protocol):
    """Both methods raise InstagramError."""

    def send_text(
        self, message: IncomingMessage, text: str, quick_replies: Sequence[str] = ()
    ) -> None: ...

    def send_typing(self, message: IncomingMessage) -> None: ...


@dataclass(frozen=True)
class Answer:
    text: str
    path: str  # how it was found, for the log
    choices: tuple[Choice, ...] = ()


class Bot:
    """Answers messages. `handle` may run on several threads at once."""

    def __init__(
        self,
        *,
        llm: VisionLLM,
        marketplace: Marketplace,
        messenger: Messenger,
        state: State,
        download_reel: Callable[[str, Path], Path],
        download_attachment: Callable[[str, Path], None],
        reel_senders: Collection[str] = (),
        reel_everyone: bool = False,
        clock: Callable[[], float] = time.monotonic,
        slow_after_s: float = SLOW_AFTER_S,
    ) -> None:
        self._llm = llm
        self._marketplace = marketplace
        self._messenger = messenger
        self._state = state
        self._download_reel = download_reel
        self._download_attachment = download_attachment
        self._reel_senders = frozenset(reel_senders)
        self._reel_everyone = reel_everyone
        self._clock = clock
        self._slow_after_s = slow_after_s
        self._help = Throttle(1, HELP_WINDOW_S, clock)

    def handle(self, message: IncomingMessage) -> None:
        """Answer the message. Logs no names, texts or addresses."""
        started = self._clock()
        if message.kind is MessageKind.TEXT:
            answer = self._answer_text(message)
        elif message.kind is MessageKind.OTHER:
            path = f"not supported ({message.attachment_type})"
            if message.attachment_shape:
                path += f" [{message.attachment_shape}]"
            answer = self._once(message, CANNOT_OPEN, path)
        else:
            answer = self._find_answer(message, started)
            # Before sending: a button can be tapped at once. Also forgets old choices.
            self._state.save_choices(message.sender_id, answer.choices)
        found = self._clock() - started
        if answer.text and not self._send(message, answer):
            return
        log.info(
            "%s answered: %s, %.1f s (found in %.1f s)",
            message.kind, answer.path, self._clock() - started, found,
        )  # fmt: skip

    def refuse(self, message: IncomingMessage, reason: Refusal) -> None:
        """Tell the sender that the inbox dropped the message."""
        text = BUSY if reason is Refusal.BUSY else TOO_MANY
        self._send(message, Answer(text, "refused"))

    def _send(self, message: IncomingMessage, answer: Answer) -> bool:
        buttons = [str(number) for number in range(1, len(answer.choices) + 1)]
        try:
            self._messenger.send_text(message, answer.text, buttons)
        except InstagramError as exc:
            log.error("%s: reply not sent: %s", message.kind, exc)
            return False
        return True

    def _answer_text(self, message: IncomingMessage) -> Answer:
        match = NUMBER.fullmatch(message.text)
        choices = self._state.choices(message.sender_id) if match else []
        if match is None or not choices:
            return self._once(message, HELP, "help")
        number = int(match[1])
        if number > len(choices):
            return Answer(_choice_range(len(choices)), "no such choice")
        return Answer(format_choice(choices[number - 1]), "choice")

    def _once(self, message: IncomingMessage, text: str, path: str) -> Answer:
        """The text once per sender and window, so that two bots cannot chat forever."""
        if self._help.allow((message.sender_id, message.kind)):
            return Answer(text, path)
        return Answer("", f"{path}, silent")

    def _find_answer(self, message: IncomingMessage, started: float) -> Answer:
        # On its own thread: Meta takes seconds to accept it.
        typing = threading.Thread(target=self._show_typing, args=(message,), daemon=True)
        typing.start()
        with self._slow_notice(message):
            answer = self._answer(message, started)
        typing.join(TYPING_WAIT_S)  # it should not arrive after the reply
        return answer

    def _show_typing(self, message: IncomingMessage) -> None:
        try:
            self._messenger.send_typing(message)
        except Exception as exc:  # only cosmetic
            log.info("typing indicator failed: %s", type(exc).__name__)

    @contextmanager
    def _slow_notice(self, message: IncomingMessage) -> Iterator[None]:
        """Ask for patience if it takes long, but never after the block has ended."""
        lock, done = threading.Lock(), threading.Event()

        def notify() -> None:
            with lock:
                if done.is_set():
                    return
                try:
                    self._messenger.send_text(message, SLOW)
                except Exception as exc:
                    log.info("slow notice failed: %s", type(exc).__name__)

        timer = threading.Timer(self._slow_after_s, notify)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            with lock:  # a notice that is being sent arrives before the answer
                done.set()

    def _answer(self, message: IncomingMessage, started: float) -> Answer:
        try:
            if message.kind is MessageKind.REEL:
                return self._answer_reel(message, started)
            if message.kind is MessageKind.POST:
                return self._answer_post(message)
            return self._answer_upload(message)
        except LLMTimeout:
            log.warning("LLM timed out")
            return Answer(TIMED_OUT, "timed out")
        except LLMError as exc:
            log.warning("LLM failed: %s", _safe(exc))
        except Exception as exc:  # one bad message must not stop the bot
            log.error("unexpected error: %s", type(exc).__name__)
        return Answer(FAILED, "failed")

    def _answer_reel(self, message: IncomingMessage, started: float) -> Answer:
        """The caption first; the reel video only if the caption is not enough."""
        from_caption, caption_error = self._find_from_caption(message.caption)
        if from_caption and is_confident_match(from_caption, CAPTION_MIN_CONFIDENCE):
            return _found(from_caption, Source.CAPTION, "caption")

        nothing_found = CAPTION_NOT_ENOUGH
        frames: list[bytes] = []
        try:
            frames = self._reel_frames(message, started)
        except ReelTooLarge as exc:
            log.warning("reel video not used: %s", _safe(exc))
            nothing_found = REEL_TOO_LARGE
        if frames:
            try:
                result = self._find(frames, message.caption)
                return _found(result, Source.IMAGES, "video")
            except LLMError as exc:
                if from_caption is None:
                    raise
                log.warning("video: LLM failed: %s", _safe(exc))
        # "Not a car" from the caption alone means little, so only a guess is shown.
        if from_caption and from_caption.guess.is_car and from_caption.guess.make:
            return _found(from_caption, Source.CAPTION, "caption, unsure")
        if caption_error:
            raise caption_error
        return Answer(nothing_found, "nothing found")

    def _answer_post(self, message: IncomingMessage) -> Answer:
        """Use the official post media + caption in one call; fall back to caption only."""
        frames = self._post_frames(message)
        if frames:
            return _found(self._find(frames, message.caption), Source.IMAGES, "image")
        from_caption, caption_error = self._find_from_caption(message.caption)
        if from_caption and is_confident_match(from_caption, CAPTION_MIN_CONFIDENCE):
            return _found(from_caption, Source.CAPTION, "caption")
        if from_caption and from_caption.guess.is_car and from_caption.guess.make:
            return _found(from_caption, Source.CAPTION, "caption, unsure")
        if caption_error:
            raise caption_error
        return Answer(POST_NOT_ENOUGH, "nothing found")

    def _find_from_caption(self, caption: str) -> tuple[ReelResult | None, LLMError | None]:
        if not caption.strip():
            return None, None
        try:
            return self._find([], caption), None
        except LLMError as exc:  # the video may still work
            log.warning("caption: LLM failed: %s", _safe(exc))
            return None, exc

    def _reel_frames(self, message: IncomingMessage, started: float) -> list[bytes]:
        """Frames of the reel, or [] if its video may not or cannot be fetched.

        ReelTooLarge propagates.
        """
        allowed = self._reel_everyone or message.sender_id in self._reel_senders
        if not allowed or not message.url:
            return []
        if self._clock() - started >= VIDEO_START_MAX_S:
            log.warning("reel video not tried: no time left")
            return []
        try:
            with _work_folder() as folder:
                video = self._download_reel(message.url, Path(folder))
                return extract_frames(video, max_seconds=FRAMES_MAX_S)
        except ReelTooLarge:
            raise
        except (ReelDownloadError, MediaError, OSError) as exc:
            log.warning("reel video not available: %s", _safe(exc))
            return []

    def _post_frames(self, message: IncomingMessage) -> list[bytes]:
        """Frames of the post's image (a video post may give a video), or []."""
        if not message.url:
            return []
        try:
            with _work_folder() as folder:
                file = Path(folder) / "post"
                self._download_attachment(message.url, file)
                return _upload_frames(file)
        except (AttachmentError, MediaError, OSError) as exc:
            log.warning("post image not available: %s", _safe(exc))
            return []

    def _answer_upload(self, message: IncomingMessage) -> Answer:
        try:
            with _work_folder() as folder:
                file = Path(folder) / "upload"
                self._download_attachment(message.url, file)
                frames = _upload_frames(file)
        except (AttachmentError, MediaError, OSError) as exc:
            log.warning("upload not readable: %s", _safe(exc))
            if isinstance(exc, AttachmentTooLarge | VideoTooLong):
                return Answer(TOO_LARGE, "too large")
            return Answer(BAD_FILE, "unreadable file")
        return _found(self._find(frames, ""), Source.IMAGES, "upload")

    def _find(self, frames: list[bytes], caption: str) -> ReelResult:
        return find_car(frames, caption, self._llm, self._marketplace)


def _found(result: ReelResult, source: Source, path: str) -> Answer:
    reply = format_dm(result, source)
    return Answer(reply.text, path, reply.choices)


def _choice_range(count: int) -> str:
    if count == 1:
        return "Tek seçenek var: 1 yazabilirsin."
    return f"1 ile {count} arasında bir numara yazar mısın?"


def _upload_frames(file: Path) -> list[bytes]:
    if sniff_kind(file) is FileKind.IMAGE:
        return [image_frame(file)]
    if probe_duration(file) > MAX_DURATION_S:
        raise VideoTooLong("Video is too long")
    return extract_frames(file, max_seconds=FRAMES_MAX_S)


def _work_folder() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="reels2s_", ignore_cleanup_errors=True)


def _safe(exc: Exception) -> str:
    """Log text; the rest may quote file paths, ffmpeg output or the caption."""
    if isinstance(exc, LLMError):
        return str(exc).split(":")[0]
    if isinstance(exc, ReelDownloadError | AttachmentError):
        return str(exc)
    return type(exc).__name__
