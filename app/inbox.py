"""Queue between the webhook, which must answer fast, and the bot."""

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from enum import StrEnum

from app.instagram.webhook import IncomingMessage, MessageKind
from app.throttle import Throttle

WORKERS = 2
MAX_PENDING = 20
WINDOW_S = 600.0
MAX_PER_SENDER = 10  # reels, photos and videos, which cost money
MAX_TEXTS_PER_SENDER = 20  # everything else
MAX_NOTICES = 20  # to all senders together

log = logging.getLogger(__name__)


class Refusal(StrEnum):
    """Why a message was dropped."""

    REPEATED = "repeated"
    BUSY = "too many waiting"
    TOO_MANY = "too many from one sender"


class Inbox:
    """Runs the handler on worker threads; drops repeats and floods.

    `first_time` says whether a message id is new. `on_refused` may tell the
    sender; it is called on its own thread, once per sender and window.
    """

    def __init__(
        self,
        handler: Callable[[IncomingMessage], None],
        *,
        first_time: Callable[[str], bool],
        on_refused: Callable[[IncomingMessage, Refusal], None] = lambda message, reason: None,
        clock: Callable[[], float] = time.monotonic,
        executor: Executor | None = None,
        notice_executor: Executor | None = None,
    ) -> None:
        self._handler = handler
        self._first_time = first_time
        self._on_refused = on_refused
        self._executor = executor or ThreadPoolExecutor(max_workers=WORKERS)
        self._notice_executor = notice_executor or ThreadPoolExecutor(max_workers=1)
        self._media = Throttle(MAX_PER_SENDER, WINDOW_S, clock)
        self._texts = Throttle(MAX_TEXTS_PER_SENDER, WINDOW_S, clock)
        self._notices = Throttle(1, WINDOW_S, clock)
        self._all_notices = Throttle(MAX_NOTICES, WINDOW_S, clock)
        self._lock = threading.Lock()
        self._pending = 0

    def add(self, message: IncomingMessage) -> bool:
        """Queue the message. False if it was dropped."""
        refusal = self._refusal(message)
        if refusal:
            log.info("%s dropped: %s", message.kind, refusal)
            self._notify(message, refusal)
            return False
        try:
            self._executor.submit(self._run, message)
        except RuntimeError:  # shutting down
            self._release()
            return False
        return True

    def close(self) -> None:
        """Finish what is running, forget what is waiting."""
        self._executor.shutdown(wait=True, cancel_futures=True)
        self._notice_executor.shutdown(wait=True, cancel_futures=True)

    def _refusal(self, message: IncomingMessage) -> Refusal | None:
        """Why the message is not wanted; otherwise None, and a place is taken."""
        if not self._first_time(message.mid):  # Meta sends again if it saw no answer
            return Refusal.REPEATED
        # Texts must not use up the sender's limit for reels.
        throttle = self._media if _is_media(message) else self._texts
        with self._lock:
            if self._pending >= MAX_PENDING:
                return Refusal.BUSY
            if not throttle.allow(message.sender_id):
                return Refusal.TOO_MANY
            self._pending += 1
        return None

    def _notify(self, message: IncomingMessage, refusal: Refusal) -> None:
        if refusal is Refusal.REPEATED or not _is_media(message):
            return
        if not (self._notices.allow(message.sender_id) and self._all_notices.allow("all")):
            return
        try:
            self._notice_executor.submit(self._run_notice, message, refusal)
        except RuntimeError:  # shutting down
            pass

    def _run_notice(self, message: IncomingMessage, refusal: Refusal) -> None:
        try:
            self._on_refused(message, refusal)
        except Exception as exc:  # would be swallowed by the executor
            log.error("notice failed: %s", type(exc).__name__)

    def _run(self, message: IncomingMessage) -> None:
        try:
            self._handler(message)
        except Exception as exc:  # would be swallowed by the executor
            log.error("handler failed: %s", type(exc).__name__)
        finally:
            self._release()

    def _release(self) -> None:
        with self._lock:
            self._pending -= 1


def _is_media(message: IncomingMessage) -> bool:
    return message.kind not in (MessageKind.TEXT, MessageKind.OTHER)
