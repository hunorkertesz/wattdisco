"""The once-a-day look for a newer version (core/updates.py). No test asks GitHub."""

from wattdisco.core.updates import EVERY_S, RETRY_S, Updates, parse


class Github:
    def __init__(self, tag):
        self.tag, self.asked = tag, 0

    def __call__(self):
        self.asked += 1
        if self.tag is None:
            raise OSError("offline")
        return self.tag


def make(tmp_path, tag, current="1.6.3", at=1_000_000.0):
    clock, github = [at], Github(tag)
    return Updates(tmp_path / "update.json", current, github, lambda: clock[0]), github, clock


def test_versions():
    assert parse("v1.10.0") > parse("1.9.9")
    assert parse("v2.0.0-beta") is None and parse("latest") is None and parse(None) is None


def test_a_newer_version_is_told_once_a_day(tmp_path):
    updates, github, clock = make(tmp_path, "v1.7.0")
    s = updates.status()
    assert s["available"] == "1.7.0" and s["url"].endswith("/releases/tag/v1.7.0")
    updates.status()
    assert github.asked == 1
    again, github, clock = make(tmp_path, "v1.8.0", at=1_000_000.0 + 60)  # the next start: the answer was kept
    assert again.status()["available"] == "1.7.0" and github.asked == 0
    clock[0] += EVERY_S
    assert again.status()["available"] == "1.8.0"


def test_same_or_older_or_strange_answers_say_nothing(tmp_path):
    for i, tag in enumerate(("v1.6.3", "v1.5.0", "nightly", "<b>9.9.9</b>")):
        assert make(tmp_path / str(i), tag)[0].status()["available"] is None


def test_offline_is_quiet_and_not_asked_on_every_screen(tmp_path):
    updates, github, clock = make(tmp_path, None)
    assert updates.status()["available"] is None and updates.status()["on"]
    assert github.asked == 1
    clock[0] += RETRY_S
    updates.status()
    assert github.asked == 2


def test_switched_off_never_asks(tmp_path):
    updates, github, _ = make(tmp_path, "v1.7.0")
    updates.set_on(False)
    assert updates.status() == {"supported": True, "on": False, "current": "1.6.3", "available": None, "url": None}
    assert not make(tmp_path, "v1.7.0")[0].on and github.asked == 0  # and it is remembered


def test_a_damaged_file_is_no_problem(tmp_path):
    (tmp_path / "update.json").write_text("[1, 2")
    assert make(tmp_path, "v1.7.0")[0].status()["available"] == "1.7.0"
