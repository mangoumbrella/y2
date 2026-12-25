import hashlib
import pathlib
import struct

import pytest

from y2 import _asc_api
from y2.__main__ import app

from conftest import skip_on_windows

pytestmark = skip_on_windows("Releasing an app on the App Store needs a Mac.")

PHONE = "APP_IPHONE_67"
PAD = "APP_IPAD_PRO_3GEN_129"
SHOTS = "/v1/appScreenshots"
SETS = "/v1/appScreenshotSets"


def png(width, height, label):
    header = struct.pack(">I4sIIBB", 13, b"IHDR", width, height, 8, 2)
    # A chunk that differs, so that each image has a checksum of its own.
    text = struct.pack(">I4s", 8, b"tEXt") + label.encode().ljust(8) + bytes(4)
    return b"\x89PNG\r\n\x1a\n" + header + bytes(7) + text + struct.pack(">I4s", 0, b"IDAT")


def phone(label):
    return png(1320, 2868, label)


def checksum(data):
    return hashlib.md5(data).hexdigest()


class FakeAsc:
    """App Store Connect with a version in two languages."""

    def __init__(self):
        # By locale, the display type of each set. By set, its screenshots.
        self.sets = {"en-US": {}, "ja": {}}
        self.shots = {}
        self.state = "COMPLETE"
        self.sent = []

    def add_set(self, locale, display, *images, state="COMPLETE"):
        id = f"{locale}-{display}"
        self.sets[locale][id] = display
        self.shots[id] = [
            (f"old{number}", checksum(data), state)
            for number, data in enumerate(images, 1)
        ]

    def get(self, path):
        path = path.partition("?")[0]
        parts = path.split("/")
        if path == "/v1/apps":
            return {"data": [{"id": "app"}]}
        if path == "/v1/apps/app/appStoreVersions":
            state = {"appVersionState": "PREPARE_FOR_SUBMISSION"}
            return {"data": [{"id": "v", "attributes": state}]}
        if path == "/v1/appStoreVersions/v/appStoreVersionLocalizations":
            return {"data": [{"id": l, "attributes": {"locale": l}} for l in self.sets]}
        if path.endswith("/appScreenshotSets"):
            return {
                "data": [
                    {"id": id, "attributes": {"screenshotDisplayType": display}}
                    for id, display in self.sets[parts[3]].items()
                ]
            }
        if path.endswith("/appScreenshots"):
            return {
                "data": [
                    {
                        "id": id,
                        "attributes": {
                            "fileName": f"{id}.png",
                            "sourceFileChecksum": sum,
                            "assetDeliveryState": {"state": state},
                        },
                    }
                    for id, sum, state in self.shots[parts[3]]
                ]
            }
        if path.startswith(SHOTS):
            errors = [{"code": "BAD", "description": "Wrong size."}]
            delivery = {"state": self.state, "errors": errors}
            return {"data": {"attributes": {"assetDeliveryState": delivery}}}
        raise AssertionError(path)

    def request(self, method, token, path, body):
        if method == "GET":
            return self.get(path)
        self.sent.append((method, path, body and body["data"]))
        if path in (SHOTS, SETS):
            number = sum(sent[1] == path for sent in self.sent)
            return {"data": {"id": f"new{number}", "attributes": {"uploadOperations": []}}}
        return {}

    @property
    def paths(self):
        return [(method, path) for method, path, _ in self.sent]


@pytest.fixture
def asc(tmp_path, monkeypatch):
    fake = FakeAsc()
    monkeypatch.setattr(_asc_api, "_request", fake.request)
    monkeypatch.setattr(_asc_api, "send", lambda method, token, path: fake.get(path))
    monkeypatch.setattr(_asc_api, "upload", lambda operations, data: None)
    monkeypatch.setattr(_asc_api, "api_key", lambda name: None)
    monkeypatch.setattr(_asc_api, "bearer_token", lambda key: "token")
    monkeypatch.setattr(_asc_api.time, "sleep", lambda seconds: None)
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    pathlib.Path("y2.json").write_text('{"asc": {"bundleId": "com.example.App"}}')
    return fake


def write(locale, **images):
    folder = pathlib.Path("shots", locale)
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in images.items():
        (folder / f"{name}.png").write_bytes(data)


def run(*args):
    with pytest.raises(SystemExit) as error:
        app(["asc", "app-store", "screenshots", "2026.3", "--dir", "shots", *args])
    return error.value.code


def test_nothing_is_sent_without_yes(asc, capsys):
    write("en-US", a=phone("a"))
    assert run() == 0
    assert not asc.sent
    assert "Dry run" in capsys.readouterr().err


def test_a_new_device_gets_a_set_and_its_screenshots_in_order(asc):
    write("en-US", b=phone("b"), a=phone("a"), pad=png(2732, 2048, "pad"))
    assert run("--yes") == 0
    assert asc.paths == [
        ("POST", SETS),
        ("POST", SHOTS),
        ("PATCH", f"{SHOTS}/new1"),
        ("POST", SETS),
        ("POST", SHOTS),
        ("PATCH", f"{SHOTS}/new2"),
        ("POST", SHOTS),
        ("PATCH", f"{SHOTS}/new3"),
    ]
    created = [data for method, path, data in asc.sent if (method, path) == ("POST", SETS)]
    assert [data["attributes"]["screenshotDisplayType"] for data in created] == [PAD, PHONE]
    assert created[0]["relationships"]["appStoreVersionLocalization"]["data"]["id"] == "en-US"
    names = [d["attributes"]["fileName"] for m, p, d in asc.sent if (m, p) == ("POST", SHOTS)]
    assert names == ["pad.png", "a.png", "b.png"]
    assert asc.sent[2][2]["attributes"] == {
        "uploaded": True,
        "sourceFileChecksum": checksum(png(2732, 2048, "pad")),
    }


def test_an_apple_watch_screenshot_goes_in_a_set_of_its_own(asc):
    write("en-US", phone=phone("a"), watch=png(416, 496, "watch"))
    assert run("--yes") == 0
    created = [data for method, path, data in asc.sent if (method, path) == ("POST", SETS)]
    displays = [data["attributes"]["screenshotDisplayType"] for data in created]
    assert displays == [PHONE, "APP_WATCH_SERIES_10"]


def test_screenshots_that_are_the_same_are_not_sent(asc, capsys):
    asc.add_set("en-US", PHONE, phone("a"), phone("b"))
    write("en-US", a=phone("a"), b=phone("b"))
    assert run("--yes") == 0
    assert not asc.sent
    assert "Nothing to do." in capsys.readouterr().err


def test_only_what_changed_is_replaced(asc):
    asc.add_set("en-US", PHONE, phone("a"), phone("b"), phone("c"))
    write("en-US", a=phone("a"), b=phone("new"), c=phone("c"))
    assert run("--yes") == 0
    set_id = f"en-US-{PHONE}"
    assert asc.paths == [
        ("DELETE", f"{SHOTS}/old2"),
        ("POST", SHOTS),
        ("PATCH", f"{SHOTS}/new1"),
        ("PATCH", f"{SETS}/{set_id}/relationships/appScreenshots"),
    ]
    assert asc.sent[1][2]["relationships"]["appScreenshotSet"]["data"]["id"] == set_id
    assert [entry["id"] for entry in asc.sent[3][2]] == ["old1", "new1", "old3"]


def test_one_added_at_the_end_needs_no_reordering(asc):
    asc.add_set("en-US", PHONE, phone("a"))
    write("en-US", a=phone("a"), b=phone("b"))
    assert run("--yes") == 0
    assert asc.paths == [("POST", SHOTS), ("PATCH", f"{SHOTS}/new1")]


def test_a_new_order_sends_no_image(asc):
    asc.add_set("en-US", PHONE, phone("a"), phone("b"))
    write("en-US", x=phone("b"), y=phone("a"))
    assert run("--yes") == 0
    assert asc.paths == [
        ("PATCH", f"{SETS}/en-US-{PHONE}/relationships/appScreenshots")
    ]
    assert [entry["id"] for entry in asc.sent[0][2]] == ["old2", "old1"]


def test_one_that_failed_before_is_sent_again(asc):
    asc.add_set("en-US", PHONE, phone("a"), state="FAILED")
    write("en-US", a=phone("a"))
    assert run("--yes") == 0
    assert asc.paths == [
        ("DELETE", f"{SHOTS}/old1"),
        ("POST", SHOTS),
        ("PATCH", f"{SHOTS}/new1"),
    ]


def test_devices_and_languages_with_no_files_are_left_alone(asc, capsys):
    asc.add_set("en-US", PAD, png(2048, 2732, "pad"))
    asc.add_set("ja", PHONE, phone("ja"))
    write("en-US", a=phone("a"))
    assert run("--yes") == 0
    assert ("DELETE", f"{SHOTS}/old1") not in asc.paths
    error = capsys.readouterr().err
    assert "no folder for: ja" in error
    assert f"en-US {PAD}: no files, left alone" in error


def test_a_screenshot_that_app_store_connect_rejects_is_an_error(asc, capsys):
    asc.state = "FAILED"
    write("en-US", a=phone("a"))
    assert run("--yes") == 1
    assert "BAD: Wrong size." in capsys.readouterr().err


def test_problems_stop_everything(asc, capsys):
    write("en-US", a=phone("a"), odd=png(100, 100, "odd"), same=phone("a"))
    pathlib.Path("shots/en-US/broken.png").write_bytes(b"no")
    pathlib.Path("shots/en-US/notes.txt").write_text("ignored")
    write("fr-FR", a=phone("fr"))
    assert run("--yes") == 1
    assert not asc.sent
    error = capsys.readouterr().err.replace("\n", " ")
    assert "odd.png: 100x100 is not a screenshot size" in error
    assert "broken.png: not a PNG or JPEG image" in error
    assert f"en-US {PHONE}: the same image more than once" in error
    assert "fr-FR: not a language of this version" in error


def test_more_than_ten_for_a_device_is_an_error(asc, capsys):
    write("en-US", **{f"s{number:02}": phone(str(number)) for number in range(11)})
    assert run("--yes") == 1
    assert "11 screenshots, limit is 10" in capsys.readouterr().err
