import hashlib
import pathlib
import struct

import pytest

from y2 import _asc_api, _image
from y2.__main__ import app

from conftest import skip_on_windows

pytestmark = skip_on_windows("Releasing an app on the App Store needs a Mac.")

HEADER = "PRODUCT_PAGE_HEADER_ASSET"
SEARCH = "APP_STORE_SEARCH_RESULTS_ASSET"
IMAGES = "/v1/appAssetLibraryImages"
PLACEMENTS = "/v1/appAssetLibraryPlacements"


def png(width, height, color_type=2, chunks=b""):
    header = struct.pack(">I4sIIBB", 13, b"IHDR", width, height, 8, color_type)
    return (
        b"\x89PNG\r\n\x1a\n" + header + bytes(7) + chunks + struct.pack(">I4s", 0, b"IDAT")
    )


def jpeg(width, height):
    app0 = b"\xff\xe0" + struct.pack(">H", 4) + bytes(2)
    return b"\xff\xd8" + app0 + b"\xff\xc0" + struct.pack(">HBHH", 11, 8, height, width)


HEADER_PNG = png(3840, 1646)
HEADER_NAME = f"header-{hashlib.md5(HEADER_PNG).hexdigest()}"


def spec(kind, ratio, smallest, largest, extensions):
    return {
        "compatiblePlacementTypes": [kind],
        "aspectRatio": ratio,
        "dimensions": {
            "minWidth": smallest[0],
            "minHeight": smallest[1],
            "maxWidth": largest[0],
            "maxHeight": largest[1],
        },
        "alphaAllowed": False,
        "fileExtensions": extensions,
        "maxFileSize": 1000,
    }


SPECS = [
    spec(HEADER, "21:9", (3840, 1646), (3840, 1646), [".png"]),
    spec(SEARCH, "3:2", (1920, 1280), (3840, 2560), [".jpg", ".jpeg", ".png"]),
]


class FakeAsc:
    """App Store Connect with a version in two languages."""

    def __init__(self):
        # Library images by id, and placements by locale.
        self.images = {}
        self.placed = {"en-US": [], "ja": []}
        self.processed = ["UPLOAD_COMPLETE", "PREPARE_FOR_SUBMISSION"]
        self.sent = []

    def get(self, path):
        path = path.partition("?")[0]
        if path == "/v1/apps":
            return {"data": [{"id": "app"}]}
        if path == "/v1/apps/app/appStoreVersions":
            state = {"appVersionState": "PREPARE_FOR_SUBMISSION"}
            return {"data": [{"id": "v", "attributes": state}]}
        if path == "/v1/appStoreVersions/v/appStoreVersionLocalizations":
            return {
                "data": [{"id": l, "attributes": {"locale": l}} for l in self.placed]
            }
        if path == "/v1/appAssetLibraryRefData":
            return {"data": [{"attributes": {"imageSpecs": SPECS}}]}
        if path == "/v1/apps/app/assetLibrary":
            return {"data": {"id": "library"}}
        if path == "/v1/appAssetLibraries/library/images":
            return {
                "data": [
                    {"id": id, "attributes": {"referenceName": name, "state": state}}
                    for id, (name, state) in self.images.items()
                ]
            }
        if path.startswith("/v1/appStoreVersionLocalizations/"):
            placed = self.placed[path.split("/")[3]]
            return {
                "data": [
                    {
                        "id": id,
                        "attributes": {"placementType": kind},
                        "relationships": {
                            "image": {"data": {"type": "i", "id": id}},
                            "video": {},
                        },
                    }
                    for id, kind, _ in placed
                ],
                "included": [
                    {"type": "i", "id": id, "attributes": {"referenceName": name}}
                    for id, _, name in placed
                ],
            }
        if path.startswith(IMAGES):
            state = self.processed[0]
            if len(self.processed) > 1:
                self.processed.pop(0)
            details = [{"code": "BAD", "description": "Too dark."}]
            return {"data": {"attributes": {"state": state, "stateDetails": details}}}
        raise AssertionError(path)

    def request(self, method, token, path, body):
        if method == "GET":
            return self.get(path)
        self.sent.append((method, path, body and body["data"]))
        if path == IMAGES:
            number = sum(sent[1] == IMAGES for sent in self.sent)
            return {"data": {"id": f"new{number}", "attributes": {"uploadOperations": []}}}
        return {}

    @property
    def paths(self):
        return [(method, path) for method, path, _ in self.sent]

    @property
    def created(self):
        return [
            (
                data["relationships"]["appStoreVersionLocalization"]["data"]["id"],
                data["attributes"]["placementType"],
                data["relationships"]["image"]["data"]["id"],
            )
            for method, path, data in self.sent
            if (method, path) == ("POST", PLACEMENTS)
        ]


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
    pathlib.Path("header.png").write_bytes(HEADER_PNG)
    for locale in fake.placed:
        pathlib.Path(locale).mkdir()
        # A chunk that differs, so that each language has an image of its own.
        text = struct.pack(">I4s", 5, b"tEXt") + locale.encode().ljust(5) + bytes(4)
        pathlib.Path(locale, "s.png").write_bytes(png(1920, 1280, chunks=text))
    return fake


def run(*args):
    with pytest.raises(SystemExit) as error:
        app(["asc", "app-store", "assets", "2026.3", *args])
    return error.value.code


def test_nothing_is_sent_without_yes(asc):
    assert run("--header", "header.png") == 0
    assert not asc.sent


def test_one_header_is_uploaded_once_for_every_language(asc):
    assert run("--header", "header.png", "--yes") == 0
    assert asc.paths == [
        ("POST", IMAGES),
        ("PATCH", f"{IMAGES}/new1"),
        ("POST", PLACEMENTS),
        ("POST", PLACEMENTS),
    ]
    assert asc.sent[0][2]["attributes"] == {
        "category": "CREATIVE_ASSETS",
        "fileName": "header.png",
        "fileSize": len(HEADER_PNG),
        "referenceName": HEADER_NAME,
    }
    assert asc.created == [("en-US", HEADER, "new1"), ("ja", HEADER, "new1")]


def test_each_language_gets_its_own_image(asc):
    assert run("--search-results", "{locale}/s.png", "--yes") == 0
    assert asc.created == [("en-US", SEARCH, "new1"), ("ja", SEARCH, "new2")]
    # Both are uploaded before anything is placed.
    assert asc.paths[:4] == [
        ("POST", IMAGES),
        ("PATCH", f"{IMAGES}/new1"),
        ("POST", IMAGES),
        ("PATCH", f"{IMAGES}/new2"),
    ]


def test_a_language_without_a_file_is_left_alone(asc, capsys):
    pathlib.Path("ja/s.png").unlink()
    assert run("--search-results", "{locale}/s.png", "--yes") == 0
    assert asc.created == [("en-US", SEARCH, "new1")]
    assert "ja search-results: no file" in capsys.readouterr().err


def test_an_image_in_place_is_not_sent_again(asc):
    asc.placed = {locale: [("p", HEADER, HEADER_NAME)] for locale in asc.placed}
    assert run("--header", "header.png", "--yes") == 0
    assert not asc.sent


def test_an_image_in_the_library_is_reused(asc):
    asc.images["old"] = (HEADER_NAME, "APPROVED")
    assert run("--header", "header.png", "--yes") == 0
    assert asc.paths == [("POST", PLACEMENTS), ("POST", PLACEMENTS)]
    assert asc.created[0] == ("en-US", HEADER, "old")


def test_an_image_that_is_still_processing_is_waited_for(asc):
    asc.images["old"] = (HEADER_NAME, "UPLOAD_COMPLETE")
    assert run("--header", "header.png", "--yes") == 0
    assert asc.processed == ["PREPARE_FOR_SUBMISSION"]
    assert asc.created[0] == ("en-US", HEADER, "old")
    assert ("POST", IMAGES) not in asc.paths


def test_an_archived_image_is_uploaded_again(asc):
    asc.images["old"] = (HEADER_NAME, "ARCHIVED")
    assert run("--header", "header.png", "--yes") == 0
    assert asc.created[0] == ("en-US", HEADER, "new1")


def test_a_different_image_is_replaced(asc):
    asc.placed = {"en-US": [("p", HEADER, "other"), ("q", SEARCH, "kept")]}
    assert run("--header", "header.png", "--yes") == 0
    assert asc.paths == [
        ("POST", IMAGES),
        ("PATCH", f"{IMAGES}/new1"),
        ("DELETE", f"{PLACEMENTS}/p"),
        ("POST", PLACEMENTS),
    ]


def test_an_image_that_fails_processing_leaves_the_old_one(asc, capsys):
    asc.placed = {"en-US": [("p", HEADER, "other")]}
    asc.processed = ["FAILED"]
    assert run("--header", "header.png", "--yes") != 0
    assert asc.paths == [("POST", IMAGES), ("PATCH", f"{IMAGES}/new1")]
    assert "BAD: Too dark." in capsys.readouterr().err


@pytest.mark.parametrize(
    "name, data, problem",
    [
        ("a.png", png(1920, 823), "1920x823, header takes 3840x1646"),
        ("a.png", png(3840, 1646, color_type=6), "has an alpha channel"),
        ("a.jpg", jpeg(3840, 1646), "has to be .png"),
        ("a.png", b"nope", "not a PNG or JPEG"),
        ("a.png", HEADER_PNG + bytes(1000), "over 1000 bytes"),
    ],
)
def test_a_bad_image_stops_before_anything_is_sent(asc, capsys, name, data, problem):
    pathlib.Path(name).write_bytes(data)
    assert run("--header", name, "--search-results", "{locale}/s.png", "--yes") != 0
    assert problem in " ".join(capsys.readouterr().err.split())
    assert not asc.sent


@pytest.mark.parametrize("args", [(), ("--header", "nope.png")])
def test_something_has_to_be_named(asc, args):
    assert run(*args, "--yes") != 0
    assert not asc.sent


def test_read_image():
    trns = struct.pack(">I4s", 2, b"tRNS") + bytes(6)
    assert _image.read(png(3, 2)) == (3, 2, False)
    assert _image.read(png(3, 2, chunks=trns)) == (3, 2, True)
    assert _image.read(jpeg(3, 2)) == (3, 2, False)
    assert _image.read(png(3, 2)[:20]) is None
    assert _image.read(b"\xff\xd8") is None
