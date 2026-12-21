import json

import pytest

from y2 import _asc_api, asc, feedback_impl as fb

from conftest import skip_on_windows

pytestmark = skip_on_windows(
    "TestFlight feedback is for apps, which need a Mac to build."
)


def submission(id, created, build="b1", **attributes):
    return {
        "id": id,
        "attributes": {
            "createdDate": created,
            "deviceModel": "iPhone17_1",
            "appPlatform": "IOS",
            "osVersion": "27.3",
            "email": "tester@example.com",
            **attributes,
        },
        "relationships": {"build": {"data": {"type": "builds", "id": build}}},
    }


BUILDS = [{"type": "builds", "id": "b1", "attributes": {"version": "62"}}]
CRASH = submission("c1", "2026-12-20T07:29:23.343Z", comment="It [crashed]")
SHOT = submission(
    "s1",
    "2026-12-21T07:29:23.343Z",
    screenshots=[{"url": "https://example.com/a/one.png?token=x"}],
)


@pytest.fixture
def api(monkeypatch):
    pages = {
        "betaFeedbackCrashSubmissions?": {"data": [CRASH], "included": BUILDS},
        "betaFeedbackScreenshotSubmissions?": {"data": [SHOT], "included": BUILDS},
        "/c1/crashLog": {"data": {"attributes": {"logText": "Incident: 1"}}},
    }

    def send(method, token, path, body=None):
        assert method == "GET"
        page = next(page for part, page in pages.items() if part in path)
        if isinstance(page, Exception):
            raise page
        return page

    monkeypatch.setattr(_asc_api, "send", send)
    monkeypatch.setattr(_asc_api, "download", lambda url: b"image")
    return pages


def test_both_kinds_come_newest_first_with_their_build(api):
    found = fb.find_submissions("t", "app", 20)
    assert [(s.kind, s.id, s.build) for s in found] == [
        ("screenshot", "s1", "62"),
        ("crash", "c1", "62"),
    ]


def test_limit_counts_both_kinds_together(api):
    assert [s.id for s in fb.find_submissions("t", "app", 1)] == ["s1"]


def test_unknown_build(api):
    api["betaFeedbackCrashSubmissions?"] = {"data": [CRASH]}
    assert fb.find_submissions("t", "app", 20)[1].build == "?"


def test_describe_leaves_out_the_email(api):
    text = fb.describe(fb.find_submissions("t", "app", 20)[1])
    assert "build 62" in text and "It [crashed]" in text
    assert "tester@example.com" not in text


@pytest.mark.parametrize(
    "text, name",
    [("Incident: 1", "crash.crash"), ('{"app_name":"A"}\n{}', "crash.ips")],
)
def test_saves_a_crash(api, tmp_path, text, name):
    api["/c1/crashLog"]["data"]["attributes"]["logText"] = text
    folder = fb.save("t", fb.find_submissions("t", "app", 20)[1], tmp_path / "new")
    assert folder.name == "2026-12-20T072923-crash-c1"
    assert (folder / name).read_text() == text
    saved = json.loads((folder / "feedback.json").read_text())
    assert saved["comment"] == "It [crashed]"
    assert "email" not in saved


@pytest.mark.parametrize(
    "answer", [{"data": None}, _asc_api.ApiError("404", transient=False)]
)
def test_a_missing_crash_log_keeps_the_rest(api, tmp_path, answer):
    api["/c1/crashLog"] = answer
    folder = fb.save("t", fb.find_submissions("t", "app", 20)[1], tmp_path)
    assert [path.name for path in folder.iterdir()] == ["feedback.json"]


def test_saves_screenshots(api, tmp_path):
    folder = fb.save("t", fb.find_submissions("t", "app", 20)[0], tmp_path)
    assert (folder / "screenshot-1.png").read_bytes() == b"image"
    assert "example.com" not in (folder / "feedback.json").read_text()


@pytest.mark.parametrize("limit", ["0", "201"])
def test_limit_is_checked(limit):
    with pytest.raises(SystemExit):
        asc.app(["testflight", "feedback", "--limit", limit])


def test_a_missing_screenshot_keeps_the_rest(api, monkeypatch, tmp_path):
    def fail(url):
        raise _asc_api.ApiError("403", transient=False)

    monkeypatch.setattr(_asc_api, "download", fail)
    folder = fb.save("t", fb.find_submissions("t", "app", 20)[0], tmp_path)
    assert [path.name for path in folder.iterdir()] == ["feedback.json"]
