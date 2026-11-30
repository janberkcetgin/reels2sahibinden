import threading
from concurrent.futures import Executor, Future

from app import inbox as inbox_module
from app.inbox import (
    MAX_NOTICES,
    MAX_PENDING,
    MAX_PER_SENDER,
    MAX_TEXTS_PER_SENDER,
    WINDOW_S,
    Refusal,
)
from app.instagram.webhook import IncomingMessage, MessageKind


class Now(Executor):
    """Runs at once, in the calling thread."""

    def submit(self, fn, /, *args, **kwargs):
        future = Future()
        future.set_result(fn(*args, **kwargs))
        return future


class Never(Executor):
    def submit(self, fn, /, *args, **kwargs):
        return Future()


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class FirstTime:
    def __init__(self):
        self.seen = set()

    def __call__(self, mid):
        is_new = mid not in self.seen
        self.seen.add(mid)
        return is_new


def Inbox(handler, **options):
    options.setdefault("notice_executor", Now())
    return inbox_module.Inbox(handler, first_time=FirstTime(), **options)


def message(mid, sender="1", kind=MessageKind.REEL):
    return IncomingMessage(mid=mid, account_id="9", sender_id=sender, kind=kind)


def test_runs_the_handler():
    seen = []
    assert Inbox(seen.append, executor=Now()).add(message("a"))
    assert seen == [message("a")]


def test_same_message_runs_once():
    seen = []
    inbox = Inbox(seen.append, executor=Now())
    assert [inbox.add(message("a")), inbox.add(message("a"))] == [True, False]
    assert len(seen) == 1


def test_one_sender_cannot_flood():
    clock = Clock()
    inbox = Inbox(lambda m: None, clock=clock, executor=Now())
    results = [inbox.add(message(str(i))) for i in range(MAX_PER_SENDER + 1)]
    assert results == [True] * MAX_PER_SENDER + [False]
    assert inbox.add(message("other", sender="2"))
    clock.now = WINDOW_S
    assert inbox.add(message("later"))


def test_texts_and_reels_have_separate_limits():
    inbox = Inbox(lambda m: None, executor=Now())
    texts = [
        inbox.add(message(f"t{i}", kind=kind))
        for i, kind in enumerate([MessageKind.TEXT, MessageKind.OTHER] * MAX_TEXTS_PER_SENDER)
    ]
    assert sum(texts) == MAX_TEXTS_PER_SENDER
    assert inbox.add(message("reel"))


def test_a_flooding_sender_is_told_once():
    clock, notices = Clock(), []
    inbox = Inbox(
        lambda m: None, clock=clock, executor=Now(), on_refused=lambda m, r: notices.append(r)
    )
    for i in range(MAX_PER_SENDER + 3):
        inbox.add(message(str(i)))
    assert notices == [Refusal.TOO_MANY]
    clock.now = WINDOW_S
    for i in range(MAX_PER_SENDER + 3):
        inbox.add(message(f"later{i}"))
    assert notices == [Refusal.TOO_MANY] * 2


def test_repeats_and_texts_are_dropped_silently():
    notices = []
    inbox = Inbox(lambda m: None, executor=Now(), on_refused=lambda m, r: notices.append(r))
    inbox.add(message("a"))
    inbox.add(message("a"))
    for i in range(MAX_TEXTS_PER_SENDER + 1):
        inbox.add(message(f"t{i}", kind=MessageKind.TEXT))
    assert notices == []


def test_a_full_queue_is_reported_to_a_limited_number_of_senders():
    notices = []
    inbox = Inbox(lambda m: None, executor=Never(), on_refused=lambda m, r: notices.append(r))
    for i in range(MAX_PENDING + MAX_NOTICES + 5):
        inbox.add(message(str(i), sender=str(i)))
    assert notices == [Refusal.BUSY] * MAX_NOTICES


def test_a_crashing_notice_is_harmless(caplog):
    def crash(*_):
        raise RuntimeError("PRIVATE")

    inbox = Inbox(lambda m: None, executor=Now(), on_refused=crash)
    for i in range(MAX_PER_SENDER + 1):
        inbox.add(message(str(i)))
    assert "notice failed: RuntimeError" in caplog.text and "PRIVATE" not in caplog.text


def test_queue_is_limited():
    inbox = Inbox(lambda m: None, executor=Never())
    results = [inbox.add(message(str(i), sender=str(i))) for i in range(MAX_PENDING + 1)]
    assert results == [True] * MAX_PENDING + [False]


def test_a_crashing_handler_frees_its_place(monkeypatch):
    monkeypatch.setattr(inbox_module, "MAX_PENDING", 1)

    def crash(_):
        raise RuntimeError("boom")

    inbox = Inbox(crash, executor=Now())
    assert inbox.add(message("a"))
    assert inbox.add(message("b"))


def test_add_does_not_wait_for_the_handler():
    release, done = threading.Event(), threading.Event()

    def slow(_):
        release.wait(5)
        done.set()

    inbox = Inbox(slow)
    assert inbox.add(message("a"))
    assert not done.is_set()
    release.set()
    inbox.close()
    assert done.is_set()


def test_log_has_no_identities(caplog):
    caplog.set_level("INFO")
    inbox = Inbox(lambda m: None, executor=Now())
    inbox.add(message("MID-1", sender="123456"))
    inbox.add(message("MID-1", sender="123456"))
    assert "repeated" in caplog.text
    assert "123456" not in caplog.text and "MID-1" not in caplog.text


def test_add_after_close():
    inbox = Inbox(lambda m: None)
    inbox.close()
    assert not inbox.add(message("a"))
