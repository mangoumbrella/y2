import io
import json
import pathlib
import urllib.parse

import pytest

from y2 import _asc_api
from y2.__main__ import app

from conftest import skip_on_windows

pytestmark = skip_on_windows("Releasing an app on the App Store needs a Mac.")

LOCALES = ("en-US", "es-ES")
WHATS_NEW = ("whats-new", "2026.3", "--file", "notes.json")


def link(entry):
    return {"type": entry["type"], "id": entry["id"]}


class FakeAsc:
    """App Store Connect with version 2026.2 live and 2026.3 in preparation."""

    def __init__(self):
        self.state = "PREPARE_FOR_SUBMISSION"
        self.release = "AFTER_APPROVAL"
        self.texts = {"v3": dict.fromkeys(LOCALES, "Old"), "v2": dict.fromkeys(LOCALES, "Old")}
        self.attached = {"v2": "b1", "v3": None}
        self.builds = {"b1": ("1", "VALID", False), "b2": ("2", "VALID", False)}
        self.submissions = {"s1": ("COMPLETE", ["v2"])}
        self.sent = []

    def version(self, id):
        name, state = {
            "v3": ("2026.3", self.state),
            "v2": ("2026.2", "READY_FOR_DISTRIBUTION"),
        }[id]
        return {
            "id": id,
            "attributes": {
                "versionString": name,
                "appVersionState": state,
                "releaseType": self.release,
                "copyright": "Example",
            },
            "relationships": {
                "build": {"data": self.attached[id] and link(self.build(self.attached[id]))},
                "appStoreVersionLocalizations": {
                    "data": [link(entry) for entry in self.localizations(id)]
                },
            },
        }

    def localizations(self, version):
        return [
            {
                "type": "appStoreVersionLocalizations",
                "id": f"{version}-{locale}",
                "attributes": {"locale": locale, "whatsNew": text},
            }
            for locale, text in self.texts[version].items()
        ]

    def build(self, id):
        number, state, expired = self.builds[id]
        return {
            "type": "builds",
            "id": id,
            "attributes": {
                "version": number,
                "processingState": state,
                "expired": expired,
                "uploadedDate": "2026-11-29T20:12:01-08:00",
            },
            "relationships": {
                "preReleaseVersion": {"data": {"type": "preReleaseVersions", "id": "p"}},
                "buildBetaDetail": {"data": {"type": "buildBetaDetails", "id": "d"}},
            },
        }

    def get(self, path):
        path, _, query = path.partition("?")
        query = dict(urllib.parse.parse_qsl(query))
        parts = path.split("/")[2:]
        if path == "/v1/apps":
            return {"data": [{"id": "app"}]}
        if path == "/v1/apps/app/appStoreVersions":
            versions = [self.version("v3"), self.version("v2")]
            if name := query.get("filter[versionString]"):
                versions = [
                    v for v in versions if v["attributes"]["versionString"] == name
                ]
            included = [self.build(id) for id in self.builds]
            included += self.localizations("v3") + self.localizations("v2")
            return {"data": versions, "included": included}
        if path == "/v1/builds":
            builds = [self.build(id) for id in self.builds]
            if number := query.get("filter[version]"):
                builds = [b for b in builds if b["attributes"]["version"] == number]
            return {
                "data": builds,
                "included": [
                    {"type": "preReleaseVersions", "id": "p", "attributes": {"version": "2026.3"}},
                    {"type": "buildBetaDetails", "id": "d", "attributes": {"externalBuildState": "IN_BETA_TESTING"}},
                ],
            }
        if parts[0] == "builds":
            values = {"installCount": 16, "sessionCount": 110, "crashCount": 0}
            return {"data": [{"dataPoints": [{"values": values}]}]}
        if parts[0] == "appStoreVersions" and parts[2] == "build":
            attached = self.attached[parts[1]]
            return {"data": self.build(attached) if attached else None}
        if parts[0] == "appStoreVersions":
            return {"data": self.localizations(parts[1])}
        if path == "/v1/reviewSubmissions":
            return {
                "data": [
                    {"id": id, "attributes": {"state": state}}
                    for id, (state, _) in self.submissions.items()
                ]
            }
        if parts[0] == "reviewSubmissions":
            return {
                "data": [
                    {"relationships": {"appStoreVersion": {"data": item and {"id": item}}}}
                    for item in self.submissions[parts[1]][1]
                ]
            }
        raise AssertionError(path)

    def request(self, method, token, path, body):
        if method == "GET":
            return self.get(path)
        self.sent.append((method, path, body["data"]))
        if path == "/v1/reviewSubmissions":
            self.submissions["new"] = ("READY_FOR_REVIEW", [])
            return {"data": {"id": "new"}}
        if path == "/v1/appStoreVersions":
            return {"data": {"id": "v3"}}
        return {}

    @property
    def paths(self):
        return [(method, path) for method, path, _ in self.sent]


@pytest.fixture
def asc(tmp_path, monkeypatch):
    fake = FakeAsc()
    monkeypatch.setattr(_asc_api, "_request", fake.request)
    monkeypatch.setattr(_asc_api, "api_key", lambda name: None)
    monkeypatch.setattr(_asc_api, "bearer_token", lambda key: "token")
    (tmp_path / ".git").mkdir()
    monkeypatch.chdir(tmp_path)
    pathlib.Path("y2.json").write_text('{"asc": {"bundleId": "com.example.App"}}')
    write_notes({"en-US": "New", "es-ES": "Nuevo"})
    return fake


def write_notes(texts):
    pathlib.Path("notes.json").write_text(json.dumps(texts), encoding="utf-8")


def run(*args):
    """Through the command line, which also covers how options are passed on."""
    with pytest.raises(SystemExit) as error:
        app(["asc", "app-store", *args])
    return error.value.code


def test_status(asc, capsys):
    assert run("status") == 0
    output = " ".join(capsys.readouterr().err.split())
    assert "2026.3 PREPARE_FOR_SUBMISSION build=None" in output
    assert "2026.2 READY_FOR_DISTRIBUTION build=1" in output
    assert "2026.3 (2) IN_BETA_TESTING uploaded=2026-11-29 installs=16" in output
    assert not asc.sent


@pytest.mark.parametrize(
    "args", [WHATS_NEW, ("attach", "2026.3", "2"), ("submit", "2026.3")]
)
def test_nothing_is_sent_without_yes(asc, args):
    asc.attached["v3"] = "b1"
    assert run(*args) == 0
    assert not asc.sent


@pytest.mark.parametrize(
    "release, carried",
    [("MANUAL", {"releaseType": "MANUAL"}), ("SCHEDULED", {})],
)
def test_create_follows_the_last_version(asc, capsys, release, carried):
    asc.state = "READY_FOR_DISTRIBUTION"
    asc.release = release
    assert run("create", "2026.4", "--yes") == 0
    ((method, path, data),) = asc.sent
    assert (method, path) == ("POST", "/v1/appStoreVersions")
    assert data["attributes"] == {
        "platform": "IOS",
        "versionString": "2026.4",
        "copyright": "Example",
        **carried,
    }
    assert data["relationships"]["app"]["data"]["id"] == "app"
    assert "Created 2026.4 with: en-US, es-ES" in capsys.readouterr().err


def test_create_needs_yes(asc):
    asc.state = "READY_FOR_DISTRIBUTION"
    assert run("create", "2026.4") == 0
    assert not asc.sent


def test_create_leaves_an_existing_version_alone(asc):
    assert run("create", "2026.3", "--yes") == 0
    assert not asc.sent


def test_create_stops_while_another_version_is_open(asc, capsys):
    assert run("create", "2026.4", "--yes") != 0
    assert "2026.3 is PREPARE_FOR_SUBMISSION" in capsys.readouterr().err
    assert not asc.sent


def test_whats_new_sends_each_language(asc):
    assert run(*WHATS_NEW, "--yes") == 0
    assert [(path, data["attributes"]) for _, path, data in asc.sent] == [
        ("/v1/appStoreVersionLocalizations/v3-en-US", {"whatsNew": "New"}),
        ("/v1/appStoreVersionLocalizations/v3-es-ES", {"whatsNew": "Nuevo"}),
    ]


def test_whats_new_leaves_the_rest_alone(asc):
    # App Store Connect may hold Windows line endings.
    asc.texts["v3"]["en-US"] = "A\r\nB"
    write_notes({"en-US": "A\nB"})
    assert run(*WHATS_NEW, "--yes") == 0
    assert not asc.sent


def test_whats_new_stops_for_a_language_that_is_not_on_the_listing(asc):
    write_notes({"en-US": "New", "zh-Hans": "新"})
    assert run(*WHATS_NEW, "--yes") != 0
    assert not asc.sent


def test_unknown_version_stops(asc):
    assert run("whats-new", "2026.9", "--file", "notes.json", "--yes") != 0
    assert not asc.sent


def test_whats_new_from_standard_input(asc, monkeypatch):
    stdin = io.TextIOWrapper(io.BytesIO('{"es-ES": "Corrección"}'.encode()))
    monkeypatch.setattr("sys.stdin", stdin)
    assert run("whats-new", "2026.3", "--file", "-", "--yes") == 0
    assert [data["attributes"] for _, _, data in asc.sent] == [{"whatsNew": "Corrección"}]


@pytest.mark.parametrize(
    "content",
    [
        None,
        "",
        "{",
        "[]",
        "{}",
        '{"en-US": 1}',
        '{"en-US": "New", "es-ES": " "}',
        json.dumps({"en-US": "x" * 4001}),
    ],
)
def test_whats_new_rejects(asc, content):
    notes = pathlib.Path("notes.json")
    notes.unlink() if content is None else notes.write_text(content)
    assert run(*WHATS_NEW, "--yes") == 1
    assert not asc.sent


def test_attach(asc):
    assert run("attach", "2026.3", "2", "--yes") == 0
    assert asc.sent == [
        (
            "PATCH",
            "/v1/appStoreVersions/v3/relationships/build",
            {"type": "builds", "id": "b2"},
        )
    ]


def test_attach_again_does_nothing(asc):
    asc.attached["v3"] = "b2"
    assert run("attach", "2026.3", "2", "--yes") == 0
    assert not asc.sent


@pytest.mark.parametrize(
    "build", [None, ("2", "PROCESSING", False), ("2", "VALID", True)]
)
def test_attach_stops_for_an_unusable_build(asc, build):
    if build:
        asc.builds["b2"] = build
    else:
        del asc.builds["b2"]
    assert run("attach", "2026.3", "2", "--yes") != 0
    assert not asc.sent


ADD_ITEM = ("POST", "/v1/reviewSubmissionItems")


def test_submit(asc):
    asc.attached["v3"] = "b2"
    assert run("submit", "2026.3", "--yes") == 0
    assert asc.paths == [
        ("POST", "/v1/reviewSubmissions"),
        ADD_ITEM,
        ("PATCH", "/v1/reviewSubmissions/new"),
    ]
    item = asc.sent[1][2]["relationships"]
    assert item["reviewSubmission"]["data"]["id"] == "new"
    assert item["appStoreVersion"]["data"]["id"] == "v3"
    assert asc.sent[2][2]["attributes"] == {"submitted": True}


@pytest.mark.parametrize("items, expected", [([], [ADD_ITEM]), (["v3"], [])])
def test_submit_continues_an_interrupted_submission(asc, items, expected):
    asc.attached["v3"] = "b2"
    asc.submissions["s2"] = ("READY_FOR_REVIEW", items)
    assert run("submit", "2026.3", "--yes") == 0
    assert asc.paths == [*expected, ("PATCH", "/v1/reviewSubmissions/s2")]


@pytest.mark.parametrize(
    "submission",
    [
        ("READY_FOR_REVIEW", ["v3", None]),
        ("READY_FOR_REVIEW", ["other"]),
        ("WAITING_FOR_REVIEW", ["v3"]),
        ("UNRESOLVED_ISSUES", ["v3"]),
    ],
)
def test_submit_never_sends_anything_else(asc, submission):
    asc.attached["v3"] = "b2"
    asc.submissions["s2"] = submission
    assert run("submit", "2026.3", "--yes") != 0
    assert not asc.sent


def test_submit_needs_a_build(asc):
    assert run("submit", "2026.3", "--yes") != 0
    assert not asc.sent


def test_submit_stops_when_already_submitted(asc):
    asc.attached["v3"] = "b2"
    asc.state = "WAITING_FOR_REVIEW"
    assert run("submit", "2026.3", "--yes") != 0
    assert not asc.sent


def test_submit_warns_about_old_text(asc, capsys):
    asc.attached["v3"] = "b2"
    asc.texts["v3"]["es-ES"] = ""
    assert run("submit", "2026.3") == 0
    output = " ".join(capsys.readouterr().err.split())
    assert "en-US: What's New is the same as in 2026.2." in output
    assert "es-ES: What's New is empty." in output
