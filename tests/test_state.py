import logging
import sqlite3
import threading

import pytest

from app.state import KEEP_S, Choice, State, StateError


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def make(tmp_path, clock=None):
    return State(tmp_path / "state.db", clock=clock or Clock())


def test_persists_across_reopen(tmp_path):
    first = make(tmp_path)
    assert first.first_time("m1")
    first.save_choices("s1", [Choice("Çiçek Ğ", "https://x/1")])
    first.close()
    second = make(tmp_path)
    assert not second.first_time("m1")
    assert second.choices("s1") == [Choice("Çiçek Ğ", "https://x/1")]
    second.close()


def test_first_time_repeat(tmp_path):
    state = make(tmp_path)
    assert state.first_time("a")
    assert not state.first_time("a")
    assert state.first_time("b")


def test_expiry_of_seen(tmp_path):
    clock = Clock()
    state = make(tmp_path, clock)
    assert state.first_time("a")
    clock.now += KEEP_S - 1
    assert not state.first_time("a")
    clock.now += 1
    assert state.first_time("a")


def test_expiry_of_choices(tmp_path):
    clock = Clock()
    state = make(tmp_path, clock)
    state.save_choices("s", [Choice("n", "u")])
    clock.now += KEEP_S - 1
    assert state.choices("s") == [Choice("n", "u")]
    clock.now += 1
    assert state.choices("s") == []


def test_expired_rows_deleted_on_write_and_open(tmp_path):
    clock = Clock()
    path = tmp_path / "state.db"
    state = State(path, clock=clock)
    state.first_time("a")
    state.save_choices("s", [Choice("n", "u")])
    clock.now += KEEP_S
    state.first_time("b")
    state.close()
    db = sqlite3.connect(path)
    assert db.execute("SELECT COUNT(*) FROM choices").fetchone()[0] == 0
    assert db.execute("SELECT mid FROM seen").fetchall() == [("b",)]
    db.close()
    clock.now += KEEP_S
    State(path, clock=clock).close()
    db = sqlite3.connect(path)
    assert db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 0
    db.close()


def test_replace_and_clear(tmp_path):
    state = make(tmp_path)
    state.save_choices("s", [Choice("a", "1"), Choice("b", "2")])
    state.save_choices("s", [Choice("c", "3")])
    assert state.choices("s") == [Choice("c", "3")]
    state.save_choices("s", [])
    assert state.choices("s") == []


def test_isolated_per_sender(tmp_path):
    state = make(tmp_path)
    state.save_choices("s1", [Choice("a", "1")])
    state.save_choices("s2", [Choice("b", "2")])
    assert state.choices("s1") == [Choice("a", "1")]
    assert state.choices("s2") == [Choice("b", "2")]
    assert state.choices("s3") == []


def test_lone_surrogate_name(tmp_path):
    state = make(tmp_path)
    state.save_choices("s", [Choice("bad\ud800", "u")])
    assert state.choices("s") == [Choice("bad\ud800", "u")]


def test_corrupt_file(tmp_path):
    path = tmp_path / "secret.db"
    path.write_bytes(b"this is not a sqlite database" * 100)
    with pytest.raises(StateError) as err:
        State(path)
    assert "secret.db" in str(err.value)
    assert str(tmp_path) not in str(err.value)
    path.unlink()


def test_directory_and_missing_parent(tmp_path):
    with pytest.raises(StateError):
        State(tmp_path)
    with pytest.raises(StateError):
        State(tmp_path / "nope" / "state.db")


def test_threads_first_time_once(tmp_path):
    state = make(tmp_path)
    results = []
    barrier = threading.Barrier(20)

    def run():
        barrier.wait()
        results.append(state.first_time("same"))

    threads = [threading.Thread(target=run) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1
    assert len(results) == 20


def test_runtime_errors_do_not_propagate(tmp_path, caplog):
    state = make(tmp_path)
    state.close()
    with caplog.at_level(logging.ERROR):
        assert state.first_time("mid-secret") is True
        state.save_choices("sender-secret", [Choice("name-secret", "https://url-secret")])
        assert state.choices("sender-secret") == []
    assert "ProgrammingError" in caplog.text
    for private in ("mid-secret", "sender-secret", "name-secret", "url-secret"):
        assert private not in caplog.text


def test_unreadable_json_row(tmp_path):
    path = tmp_path / "state.db"
    state = State(path, clock=Clock())
    state.save_choices("s", [Choice("a", "1")])
    for bad in ("not json", "[1, 2]", '{"a": 1}', "5"):
        db = sqlite3.connect(path)
        with db:
            db.execute("UPDATE choices SET choices = ?", (bad,))
        db.close()
        assert state.choices("s") == []
