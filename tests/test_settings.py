import json
import pathlib

import pytest

from y2 import _asc_api, _settings, asc_impl, gh_impl, hig_impl, xcode_impl


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    for name in ("KEY_PATH", "KEY_ID", "ISSUER_ID", "PRIVATE_KEY", "PRIVATE_KEY_PATH"):
        monkeypatch.delenv(f"Y2_ASC_{name}", raising=False)
    return tmp_path


def write(directory, data):
    (directory / "y2.json").write_text(json.dumps(data), encoding="utf-8")


def test_missing_file_means_no_settings(repo):
    settings = _settings.load()
    assert settings.get("xcode", "scheme") is None
    assert settings.directory == pathlib.Path.cwd()


def test_found_in_a_parent_with_paths_relative_to_it(repo):
    write(repo, {"xcode": {"project": "App.xcodeproj"}})
    settings = _settings.load()
    assert settings.get_path("xcode", "project") == repo / "App.xcodeproj"


def test_nearest_file_wins(repo):
    write(repo, {"bundleId": "outer"})
    write(repo / "a", {"bundleId": "inner"})
    assert _settings.load().get("bundleId") == "inner"


def test_search_stops_at_the_repository(repo):
    write(repo, {"bundleId": "outer"})
    (repo / "a" / ".git").mkdir()
    assert _settings.load().get("bundleId") is None


@pytest.mark.parametrize(
    "data",
    [
        {"bundelId": "typo"},
        {"bundleId": 1},
        {"xcode": "App"},
        {"xcode": {"testflight": {"groups": "Beta Testers"}}},
        {"hig": {"download": {"numThreads": True}}},
        {"asc": {"iap": {"yes": True}}},
        {"xcode": {"bump": {"commit": True}}},
        {"xcode": {"testflight": {"dryRun": False}}},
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


def key_file(path, key_id):
    path.write_text(json.dumps({"key_id": key_id, "issuer_id": "i", "key": "k"}))


def test_key_path_order(repo, monkeypatch):
    for name in ("flag", "env", "file"):
        key_file(repo / name, name)
    write(repo, {"asc": {"keyPath": "file"}})
    assert _asc_api.load_credentials(None)[0] == "file"
    monkeypatch.setenv("Y2_ASC_KEY_ID", "separate")
    monkeypatch.setenv("Y2_ASC_ISSUER_ID", "i")
    monkeypatch.setenv("Y2_ASC_PRIVATE_KEY", "k")
    assert _asc_api.load_credentials(None)[0] == "separate"
    monkeypatch.setenv("Y2_ASC_KEY_PATH", str(repo / "env"))
    assert _asc_api.load_credentials(None)[0] == "env"
    assert _asc_api.load_credentials(repo / "flag")[0] == "flag"


LOCALIZATIONS = {"en-US": {"name": "n", "description": "d"}}
SHARED = {
    "bundleId": "b",
    "asc": {"iap": {"productId": "p", "localizations": LOCALIZATIONS}},
}
STANDALONE = {"bundleId": "b", "productId": "p", "localizations": LOCALIZATIONS}


def test_iap_reads_y2_json(repo):
    write(repo, SHARED)
    assert asc_impl._resolve_target(None, None, None) == ("b", "p", LOCALIZATIONS)
    assert asc_impl._resolve_target(None, "B", "P")[:2] == ("B", "P")


@pytest.mark.parametrize("data", [SHARED, STANDALONE])
def test_iap_takes_other_files_without_mixing_in_y2_json(repo, data):
    write(repo, {"bundleId": "wrong", "asc": {"iap": {"productId": "wrong"}}})
    other = repo / "iap.json"
    other.write_text(json.dumps(data))
    assert asc_impl._resolve_target(other, None, None) == ("b", "p", LOCALIZATIONS)


def test_iap_template_is_a_valid_y2_json(repo, capsys):
    asc_impl.iap_template(bundle_id="b", product_id="p", locales=None)
    (repo / "y2.json").write_text(capsys.readouterr().out, encoding="utf-8")
    assert asc_impl._resolve_target(None, None, None)[:2] == ("b", "p")


def test_bump_uses_the_project(repo):
    write(repo, {"xcode": {"project": "App.xcodeproj"}})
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
