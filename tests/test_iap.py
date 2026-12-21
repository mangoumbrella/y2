import hashlib
import json
import pathlib

import pytest

from y2 import _asc_api, iap_impl
from y2.__main__ import app

from conftest import skip_on_windows

pytestmark = skip_on_windows(
    "In-app purchases are for apps, which need a Mac to build."
)

IMAGE = b"png bytes"
SCREENSHOTS = "/v1/inAppPurchaseAppStoreReviewScreenshots"


class FakeAsc:
    """App Store Connect with one purchase that has an en-US localization."""

    def __init__(self):
        self.note = None
        self.screenshot = None
        self.sent = []
        self.uploaded = None

    def request(self, method, token, path, body):
        if method != "GET":
            self.sent.append((method, path, body and body["data"].get("attributes")))
            if (method, path) == ("POST", SCREENSHOTS):
                operations = [{"offset": 0, "length": len(IMAGE)}]
                return {"data": {"id": "new", "attributes": {"uploadOperations": operations}}}
            return {}
        if path.startswith("/v1/apps?"):
            return {"data": [{"id": "app"}]}
        if path.startswith("/v1/apps/app/inAppPurchasesV2"):
            attributes = {"productId": "p", "reviewNote": self.note}
            return {"data": [{"id": "iap", "attributes": attributes}]}
        if path.endswith("/inAppPurchaseLocalizations?limit=200"):
            attributes = {"locale": "en-US", "name": "n", "description": "d"}
            return {"data": [{"id": "l", "attributes": attributes}]}
        if path == "/v2/inAppPurchases/iap/appStoreReviewScreenshot":
            return {"data": self.screenshot}
        raise AssertionError(path)

    def upload(self, operations, data):
        self.uploaded = data

    @property
    def paths(self):
        return [(method, path) for method, path, _ in self.sent]


@pytest.fixture
def asc(tmp_path, monkeypatch):
    fake = FakeAsc()
    monkeypatch.setattr(_asc_api, "_request", fake.request)
    monkeypatch.setattr(_asc_api, "upload", fake.upload)
    monkeypatch.setattr(iap_impl, "api_key", lambda name: None)
    monkeypatch.setattr(iap_impl, "bearer_token", lambda key: "token")
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    pathlib.Path("shot.png").write_bytes(IMAGE)
    pathlib.Path("note.txt").write_text("Tap Plus.\n")
    return fake


def configure(**iap):
    settings = {"asc": {"bundleId": "b", "iap": {"productId": "p", **iap}}}
    pathlib.Path("y2.json").write_text(json.dumps(settings))


def sync(*flags):
    with pytest.raises(SystemExit) as error:
        app(["asc", "iap", "sync", *flags])
    return error.value.code


def test_sync_sends_the_review_note_and_screenshot(asc):
    configure(reviewNote="note.txt", reviewScreenshot="shot.png")
    assert sync("--yes") == 0
    checksum = hashlib.md5(IMAGE).hexdigest()
    assert asc.sent == [
        ("PATCH", "/v2/inAppPurchases/iap", {"reviewNote": "Tap Plus."}),
        ("POST", SCREENSHOTS, {"fileName": "shot.png", "fileSize": len(IMAGE)}),
        ("PATCH", f"{SCREENSHOTS}/new", {"uploaded": True, "sourceFileChecksum": checksum}),
    ]
    assert asc.uploaded == IMAGE


def test_sync_only_reports_without_yes(asc):
    configure(reviewNote="note.txt", reviewScreenshot="shot.png")
    assert sync() == 0
    assert asc.sent == [] and asc.uploaded is None


def test_sync_leaves_alone_what_already_matches(asc):
    asc.note = "Tap Plus."
    checksum = hashlib.md5(IMAGE).hexdigest()
    asc.screenshot = {"id": "old", "attributes": {"sourceFileChecksum": checksum}}
    configure(
        reviewNote="note.txt",
        reviewScreenshot="shot.png",
        localizations={"en-US": {"name": "n", "description": "d"}},
    )
    assert sync("--yes") == 0
    assert asc.sent == []


def test_sync_replaces_a_different_screenshot(asc):
    asc.screenshot = {"id": "old", "attributes": {"sourceFileChecksum": "other"}}
    configure(reviewScreenshot="shot.png")
    assert sync("--yes") == 0
    assert asc.paths == [
        ("DELETE", f"{SCREENSHOTS}/old"),
        ("POST", SCREENSHOTS),
        ("PATCH", f"{SCREENSHOTS}/new"),
    ]


def test_sync_refuses_missing_files(asc, capsys):
    configure(reviewNote="nope.txt", reviewScreenshot="nope.png")
    assert sync("--yes") != 0
    assert asc.sent == []
    assert "2 problem(s)" in capsys.readouterr().err
