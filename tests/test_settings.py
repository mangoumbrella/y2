import json
import pathlib

import pytest

from y2 import _asc_api, _settings, gh_impl, hig_impl, iap_impl, xcode_impl


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for name in ("KEY", "SIGNING_KEY"):
        monkeypatch.delenv(f"Y2_ASC_{name}", raising=False)
    return tmp_path


def write(directory, data):
    (directory / "y2.json").write_text(json.dumps(data), encoding="utf-8")


def test_missing_file_means_no_settings(repo):
    settings = _settings.load()
    assert settings.get("asc", "scheme") is None
    assert settings.directory == pathlib.Path.cwd()


def test_found_in_a_parent_with_paths_relative_to_it(repo):
    write(repo, {"asc": {"project": "App.xcodeproj"}})
    settings = _settings.load()
    assert settings.get_path("asc", "project") == repo / "App.xcodeproj"


def test_nearest_file_wins(repo):
    write(repo, {"asc": {"bundleId": "outer"}})
    write(repo / "a", {"asc": {"bundleId": "inner"}})
    assert _settings.load().get("asc", "bundleId") == "inner"


def test_search_stops_at_the_repository(repo):
    write(repo, {"asc": {"bundleId": "outer"}})
    (repo / "a" / ".git").mkdir()
    assert _settings.load().get("asc", "bundleId") is None


@pytest.mark.parametrize(
    "data",
    [
        {"asc": {"bundelId": "typo"}},
        {"asc": {"bundleId": 1}},
        {"asc": "App"},
        {"asc": {"testflight": {"groups": "Beta Testers"}}},
        {"hig": {"download": {"numThreads": True}}},
        {"asc": {"iap": {"yes": True}}},
        {"asc": {"bump": {"commit": True}}},
        {"asc": {"testflight": {"dryRun": False}}},
        {"asc": {"testflight": {"changelog": ["notes"]}}},
        {"asc": {"testflight": {"changelog": {"en-US": 1}}}},
        [],
    ],
)
def test_rejects(repo, data):
    write(repo, data)
    with pytest.raises(SystemExit):
        _settings.load()


def test_comments_are_allowed(repo):
    write(repo, {"_comment": "x", "asc": {"_comment": ["y"]}})
    _settings.load()


def named_keys(repo, **keys):
    path = repo / "config" / "y2" / "config.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"asc": {"keys": keys}}), encoding="utf-8")
    (path.parent / "key.p8").touch()


def key(key_id, **changes):
    return {"keyId": key_id, "issuerId": "i", "path": "key.p8"} | changes


@pytest.mark.parametrize(
    "resolve, variable, setting",
    [
        (_asc_api.api_key, "Y2_ASC_KEY", "key"),
        (_asc_api.signing_key, "Y2_ASC_SIGNING_KEY", "signingKey"),
    ],
)
def test_key_order(repo, monkeypatch, resolve, variable, setting):
    named_keys(repo, file=key("FILE"), env=key("ENV"), flag=key("FLAG"))
    write(repo, {"asc": {setting: "file"}})
    found = resolve(None)
    assert found == ("FILE", "i", (repo / "config" / "y2" / "key.p8").resolve())
    monkeypatch.setenv(variable, "env")
    assert resolve(None).key_id == "ENV"
    assert resolve("flag").key_id == "FLAG"


def test_the_two_keys_never_stand_in_for_each_other(repo):
    named_keys(repo, one=key("ONE"))
    write(repo, {"asc": {"key": "one"}})
    assert _asc_api.signing_key(None) is None
    write(repo, {"asc": {"signingKey": "one"}})
    with pytest.raises(SystemExit):
        _asc_api.api_key(None)


@pytest.mark.parametrize(
    "found",
    [
        {},
        {"one": "text"},
        {"one": key("")},
        {"one": key(1)},
        {"one": key("ONE", path="nowhere.p8")},
    ],
)
def test_key_must_be_usable(repo, found):
    named_keys(repo, **found)
    with pytest.raises(SystemExit):
        _asc_api.api_key("one")


def test_key_without_a_user_file(repo):
    with pytest.raises(SystemExit):
        _asc_api.api_key("one")


def test_keys_cannot_be_defined_in_the_repository(repo):
    write(repo, {"asc": {"keys": {"one": key("ONE")}}})
    with pytest.raises(SystemExit):
        _settings.load()


def test_requests_go_to_app_store_connect(monkeypatch):
    seen = []

    def urlopen(request, timeout):
        seen.append(request.full_url)
        raise TimeoutError

    monkeypatch.setattr(_asc_api.urllib.request, "urlopen", urlopen)
    with pytest.raises(_asc_api.ApiError):
        _asc_api.send("GET", "token", "/v1/apps")
    assert seen == ["https://api.appstoreconnect.apple.com/v1/apps"]


def test_token_is_signed_with_the_key(tmp_path):
    import jwt
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    path = tmp_path / "key.p8"
    path.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    token = _asc_api.bearer_token(_asc_api.Key("KID", "ISS", path))
    assert jwt.get_unverified_header(token)["kid"] == "KID"
    claims = jwt.decode(
        token, private.public_key(), algorithms=["ES256"], audience="appstoreconnect-v1"
    )
    assert claims["iss"] == "ISS"


LOCALIZATIONS = {"en-US": {"name": "n", "description": "d"}}
SHARED = {
    "asc": {
        "bundleId": "b",
        "iap": {"productId": "p", "localizations": LOCALIZATIONS},
    }
}


def test_iap_reads_y2_json(repo):
    write(repo, SHARED)
    assert iap_impl._resolve_target(None, None, None) == ("b", "p", LOCALIZATIONS)
    assert iap_impl._resolve_target(None, "B", "P")[:2] == ("B", "P")


def test_iap_takes_other_files_without_mixing_in_y2_json(repo):
    write(repo, {"asc": {"bundleId": "wrong", "iap": {"productId": "wrong"}}})
    other = repo / "iap.json"
    other.write_text(json.dumps(SHARED))
    assert iap_impl._resolve_target(other, None, None) == ("b", "p", LOCALIZATIONS)


def test_iap_template_is_a_valid_y2_json(repo, capsys):
    iap_impl.iap_template(bundle_id="b", product_id="p", locales=None)
    (repo / "y2.json").write_text(capsys.readouterr().out, encoding="utf-8")
    assert iap_impl._resolve_target(None, None, None)[:2] == ("b", "p")


def test_bump_uses_the_project(repo):
    write(repo, {"asc": {"project": "App.xcodeproj"}})
    project = repo / "App.xcodeproj"
    project.mkdir()
    block = "\n\tVERSION_BUILD = 1;\n\tVERSION_STORE = 2026.1;\n"
    (project / "project.pbxproj").write_text(block * 2)
    xcode_impl.bump()
    assert (project / "project.pbxproj").read_text().count("VERSION_BUILD = 2;") == 2


def test_build_and_upload_uses_the_directory(repo, monkeypatch):
    write(repo, {})
    (repo / "fastlane").mkdir()
    (repo / "fastlane" / "Gymfile").touch()
    ran = []
    monkeypatch.setattr(
        xcode_impl.subprocess, "check_call", lambda args, **kw: ran.append(args)
    )
    xcode_impl.build_and_upload()
    assert ran[0][:3] == ["cp", "-r", repo]


def test_gh_cleanup_uses_the_base_branch(repo, monkeypatch):
    write(repo, {"gh": {"cleanup": {"baseBranch": "trunk"}}})
    monkeypatch.setattr(gh_impl, "_preflight", lambda: None)
    monkeypatch.setattr(
        gh_impl, "_git", lambda args: "work\n" if "rev-parse" in args else "trunk\nwork\n"
    )
    monkeypatch.setattr(gh_impl, "_get_merged_pr_branches", lambda: pytest.fail())
    gh_impl.cleanup()


def test_hig_download_flags_win(repo, monkeypatch):
    from y2 import hig

    write(repo, {"hig": {"download": {"to": "out", "numThreads": 2}}})
    seen = {}
    monkeypatch.setattr(hig_impl, "download", lambda **kwargs: seen.update(kwargs))
    hig.download(num_threads=3)
    assert seen == {
        "to": repo / "out",
        "num_threads": 3,
        "website_loading_wait_seconds": 5.0,
    }
