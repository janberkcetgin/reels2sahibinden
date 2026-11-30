import threading

from app.throttle import Throttle


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_limit_per_key():
    throttle = Throttle(2, 10, Clock())
    assert [throttle.allow("a") for _ in range(3)] == [True, True, False]
    assert throttle.allow("b")


def test_refused_uses_are_not_counted():
    clock = Clock()
    throttle = Throttle(1, 10, clock)
    assert throttle.allow("a")
    clock.now = 9
    assert not throttle.allow("a")
    clock.now = 10
    assert throttle.allow("a")


def test_old_keys_are_forgotten():
    clock = Clock()
    throttle = Throttle(1, 10, clock)
    for key in range(100):
        throttle.allow(key)
    clock.now = 10
    throttle.allow("new")
    assert len(throttle._recent) == 1


def test_threads():
    throttle = Throttle(5, 10)
    allowed = []
    threads = [
        threading.Thread(target=lambda: allowed.append(throttle.allow("a"))) for _ in range(30)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(allowed) == 5
