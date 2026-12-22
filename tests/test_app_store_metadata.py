import pathlib

import pytest

from y2 import _asc_api
from y2.__main__ import app

from conftest import skip_on_windows

pytestmark = skip_on_windows("Releasing an app on the App Store needs a Mac.")

VERSION = "appStoreVersionLocalizations"
APP_INFO = "appInfoLocalizations"


class FakeAsc:
    """App Store Connect with a version in two languages, and a live one."""

    def __init__(self):
        self.texts = {
            VERSION: {
                "en-US": {"description": "Old", "keywords": "a,b", "whatsNew": None},
                "ja": {"description": "古い", "keywords": "あ"},
            },
            APP_INFO: {
                "en-US": {"name": "App", "subtitle": "Old"},
                "ja": {"name": "アプリ", "subtitle": "古い"},
            },
        }
        self.sent = []

    def entries(self, resource, prefix=""):
        return {
            "data": [
                {"id": f"{prefix}{locale}", "attributes": {"locale": locale, **texts}}
                for locale, texts in self.texts[resource].items()
            ]
        }

    def request(self, method, token, path, body):
        if method != "GET":
            self.sent.append((method, path, body["data"]["attributes"]))
            return {}
        path = path.partition("?")[0]
        if path == "/v1/apps":
            return {"data": [{"id": "app"}]}
        if path == "/v1/apps/app/appStoreVersions":
            state = {"appVersionState": "PREPARE_FOR_SUBMISSION"}
            return {"data": [{"id": "v", "attributes": state}]}
        if path == f"/v1/appStoreVersions/v/{VERSION}":
            return self.entries(VERSION)
        if path == "/v1/apps/app/appInfos":
            return {
                "data": [
                    {"id": "live", "attributes": {"state": "READY_FOR_DISTRIBUTION"}},
                    {"id": "next", "attributes": {"state": "PREPARE_FOR_SUBMISSION"}},
                ]
            }
        if path == f"/v1/appInfos/next/{APP_INFO}":
            return self.entries(APP_INFO, "info-")
        raise AssertionError(path)


@pytest.fixture
def asc(tmp_path, monkeypatch):
    fake = FakeAsc()
    monkeypatch.setattr(_asc_api, "_request", fake.request)
    monkeypatch.setattr(_asc_api, "api_key", lambda name: None)
    monkeypatch.setattr(_asc_api, "bearer_token", lambda key: "token")
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    pathlib.Path("y2.json").write_text('{"asc": {"bundleId": "com.example.App"}}')
    write("en-US", description="Old\n", keywords="a,b", name="App", subtitle="Old")
    return fake


def write(locale, **texts):
    folder = pathlib.Path("store", locale)
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in texts.items():
        (folder / f"{name}.txt").write_text(text, encoding="utf-8")


def run(*args):
    with pytest.raises(SystemExit) as error:
        app(["asc", "app-store", "metadata", "2026.3", "--dir", "store", *args])
    return error.value.code


def test_text_that_is_the_same_is_not_sent(asc, capsys):
    assert run("--yes") == 0
    assert not asc.sent
    assert "Nothing to do." in capsys.readouterr().err


def test_nothing_is_sent_without_yes(asc, capsys):
    write("en-US", description="New")
    assert run() == 0
    assert not asc.sent
    assert "Dry run" in capsys.readouterr().err


def test_each_listing_gets_its_changes_in_one_request(asc):
    write("en-US", description="New", keywords="c", subtitle="Newer", release_notes="Hi")
    write("ja", name="新しい")
    assert run("--yes") == 0
    assert asc.sent == [
        ("PATCH", f"/v1/{APP_INFO}/info-en-US", {"subtitle": "Newer"}),
        (
            "PATCH",
            f"/v1/{VERSION}/en-US",
            {"description": "New", "keywords": "c", "whatsNew": "Hi"},
        ),
        ("PATCH", f"/v1/{APP_INFO}/info-ja", {"name": "新しい"}),
    ]


def test_urls_go_to_their_attributes(asc):
    write("en-US", privacy_url="https://p", marketing_url="https://m", support_url="https://s")
    assert run("--yes") == 0
    assert asc.sent == [
        ("PATCH", f"/v1/{APP_INFO}/info-en-US", {"privacyPolicyUrl": "https://p"}),
        (
            "PATCH",
            f"/v1/{VERSION}/en-US",
            {"marketingUrl": "https://m", "supportUrl": "https://s"},
        ),
    ]


def test_a_file_with_no_text_leaves_the_text_alone(asc):
    write("en-US", description="\n", promotional_text="")
    assert run("--yes") == 0
    assert not asc.sent


def test_a_language_with_no_folder_is_left_alone(asc, capsys):
    assert run("--yes") == 0
    assert "no folder for: ja" in capsys.readouterr().err


def test_other_folders_are_ignored(asc):
    write("review_information", notes="Hello")
    assert run("--yes") == 0
    assert not asc.sent


def test_a_language_that_is_not_on_the_store_stops_everything(asc, capsys):
    write("en-US", description="New")
    write("fr-FR", description="Nouveau")
    assert run("--yes") == 1
    assert not asc.sent
    assert "fr-FR: not a language of this version" in capsys.readouterr().err


def test_text_over_the_limit_stops_everything(asc, capsys):
    write("en-US", description="New", keywords="k" * 101, subtitle="s" * 31)
    assert run("--yes") == 1
    assert not asc.sent
    error = capsys.readouterr().err
    assert "keywords.txt: 101 characters, limit is 100" in error
    assert "subtitle.txt: 31 characters, limit is 30" in error


def test_a_directory_with_no_text_is_an_error(asc, capsys):
    pathlib.Path("empty").mkdir()
    with pytest.raises(SystemExit) as error:
        app(["asc", "app-store", "metadata", "2026.3", "--dir", "empty"])
    assert error.value.code == 1
    assert "has no text" in capsys.readouterr().err
