import contextlib
import json
import pathlib
import subprocess
import sys
import typing

import pytest

from y2 import _asc_api, _settings, asc, testflight_impl as tf

from conftest import skip_on_windows

pytestmark = skip_on_windows("Building and uploading an app needs a Mac.")

KEY = _asc_api.Key("KID", "ISS", pathlib.Path("key.p8"))
IOS, MACOS = tf.PLATFORMS["ios"], tf.PLATFORMS["macos"]
VISIONOS = tf.PLATFORMS["visionos"]
TARGET = tf._Target(KEY, IOS, "app", [])

BASE = {
    "asc": {
        "bundleId": "com.example.App",
        "project": "App.xcodeproj",
        "scheme": "App",
        "teamId": "TEAM",
        "testflight": {"changelog": "Version {version}."},
    },
}


def settings(tmp_path=None, *, drop=(), **testflight):
    data = json.loads(json.dumps(BASE))
    data["asc"]["testflight"].update(testflight)
    for keys in drop:
        section = data
        for key in keys[:-1]:
            section = section[key]
        del section[keys[-1]]
    return _settings.Settings(data, tmp_path / "y2.json" if tmp_path else None)


def group(name, internal=False, all_builds=False):
    return {
        "id": f"id-{name}",
        "attributes": {
            "name": name,
            "isInternalGroup": internal,
            "hasAccessToAllBuilds": all_builds,
        },
    }


@pytest.fixture
def calls(monkeypatch):
    sent = []
    monkeypatch.setattr(
        _asc_api, "_request", lambda m, t, path, body: sent.append((m, path, body)) or {}
    )
    return sent


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(_asc_api, "bearer_token", lambda key: "token")
    monkeypatch.setattr(_asc_api.time, "sleep", lambda seconds: None)


def responses(monkeypatch, *queue):
    queue = list(queue)

    def send(method, token, path, body=None):
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(_asc_api, "send", send)
    return queue


def build(state):
    return {"data": [{"id": "b1", "attributes": {"processingState": state}}]}


def detail(state):
    return {"data": {"attributes": {"externalBuildState": state}}}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for name in ("KEY", "SIGNING_KEY"):
        monkeypatch.delenv(f"Y2_ASC_{name}", raising=False)


def check_all(found):
    tf.check_settings(found)
    tf.check_build_settings(found)


def test_settings_accept_the_minimum():
    check_all(settings())


@pytest.mark.parametrize(
    "drop",
    [
        ("asc", "bundleId"),
        ("asc", "scheme"),
        ("asc", "teamId"),
        ("asc", "project"),
        ("asc", "testflight", "changelog"),
        ("asc", "testflight"),
    ],
)
def test_settings_need(drop):
    with pytest.raises(SystemExit):
        check_all(settings(drop=[drop]))


def test_settings_need_both_crashlytics_paths():
    with pytest.raises(SystemExit):
        check_all(settings(crashlytics={"uploadSymbols": "x"}))


def test_signs_with_the_account_in_xcode_by_default(monkeypatch):
    monkeypatch.setattr(_settings, "load", lambda: settings())
    assert tf.signing_arguments(None) == ["-allowProvisioningUpdates"]


@pytest.mark.parametrize(
    "platform, destination, package",
    [
        (IOS, "generic/platform=iOS", "ipa"),
        (MACOS, "generic/platform=macOS", "pkg"),
        (VISIONOS, "generic/platform=visionOS", "ipa"),
    ],
)
def test_builds_for_the_platform(tmp_path, monkeypatch, platform, destination, package):
    seen = []
    monkeypatch.setattr(tf, "_xcodebuild", lambda args, cwd, log: seen.append(args))
    (tmp_path / "export").mkdir()
    for name in ("App.ipa", "App.pkg"):
        (tmp_path / "export" / name).touch()
    found = settings(tmp_path)
    archive = tf.archive_app(found, platform, tmp_path, tmp_path, tmp_path, [])
    exported = tf.export_package(found, platform, archive, tmp_path, [])
    assert seen[0][seen[0].index("-destination") + 1] == destination
    assert exported.name == f"App.{package}"


@pytest.mark.parametrize(
    "platform, name", [(IOS, "IOS"), (MACOS, "MAC_OS"), (VISIONOS, "VISION_OS")]
)
def test_looks_for_builds_of_the_platform(monkeypatch, platform, name):
    paths = []
    monkeypatch.setattr(
        _asc_api, "get", lambda token, path: paths.append(path) or {"data": [1]}
    )
    tf.build_exists("t", TARGET._replace(platform=platform), "2026.1", "1")
    tf.check_platform("t", "app", platform)
    assert f"filter[preReleaseVersion.platform]={name}&" in paths[0]
    assert f"filter[platform]={name}&" in paths[1]


def test_every_platform_is_an_option():
    assert set(typing.get_args(asc._Platform)) == set(tf.PLATFORMS)


def test_missing_platform_stops(monkeypatch):
    monkeypatch.setattr(_asc_api, "get", lambda token, path: {"data": []})
    with pytest.raises(SystemExit):
        tf.check_platform("t", "app", MACOS)


def test_missing_platform_stops_before_the_build(run, monkeypatch):
    monkeypatch.setattr(tf, "check_platform", fail)
    monkeypatch.setattr(tf, "archive_app", lambda *args: pytest.fail())
    with pytest.raises(SystemExit):
        run()


@pytest.mark.parametrize(
    "platform, end",
    [
        (IOS, "1 2"),
        (MACOS, "1 2 --platform macos"),
        (VISIONOS, "1 2 --platform visionos"),
    ],
)
def test_resuming_keeps_the_platform(platform, end):
    assert tf._resume_command(platform, "1", "2").endswith(f"distribute {end}")


def test_signing_key_is_used_to_archive_and_export(tmp_path, monkeypatch):
    seen = []

    def xcodebuild(args, cwd, log):
        seen.append(args)
        (tmp_path / "export").mkdir(exist_ok=True)
        (tmp_path / "export" / "App.ipa").touch()

    key = _asc_api.Key("KID", "ISS", tmp_path / "AuthKey.p8")
    monkeypatch.setattr(_asc_api, "signing_key", lambda name: key)
    monkeypatch.setattr(tf, "_xcodebuild", xcodebuild)
    found = settings(tmp_path)
    signing = tf.signing_arguments("admin")
    tf.archive_app(found, IOS, tmp_path, tmp_path, tmp_path, signing)
    tf.export_package(found, IOS, tmp_path / "app.xcarchive", tmp_path, signing)
    assert len(seen) == 2
    for args in seen:
        at = args.index("-authenticationKeyPath")
        assert args[at : at + 6] == [
            "-authenticationKeyPath",
            str(tmp_path / "AuthKey.p8"),
            "-authenticationKeyID",
            "KID",
            "-authenticationKeyIssuerID",
            "ISS",
        ]


def test_missing_signing_key_stops_before_the_build(run, monkeypatch):
    monkeypatch.setattr(tf, "archive_app", lambda *args: pytest.fail())
    with pytest.raises(SystemExit):
        run(signing_key="nobody")


def test_distribute_needs_no_build_settings(run, tmp_path, monkeypatch):
    found = settings(
        tmp_path,
        drop=[("asc", "scheme"), ("asc", "teamId"), ("asc", "project")],
        crashlytics={"uploadSymbols": "nowhere"},
    )
    found._data["asc"]["signingKey"] = "nobody"
    monkeypatch.setattr(_settings, "load", lambda: found)
    distributed = []
    monkeypatch.setattr(tf, "distribute", lambda target, *a: distributed.append(a))
    tf.distribute_uploaded("2026.1", "1", platform="ios", dry_run=False, key=None)
    assert distributed == [("2026.1", "1", {"en-US": "Version 2026.1."})]
    tf.distribute_uploaded("2026.1", "1", platform="ios", dry_run=True, key=None)
    assert len(distributed) == 1


def test_distribute_sends_to_the_target(monkeypatch, no_wait):
    monkeypatch.setattr(tf, "wait_for_build", lambda *a: ({"id": "b1"}, "BETA_APPROVED"))
    sent = []
    monkeypatch.setattr(tf, "set_changelog", lambda *a: sent.append(a))
    monkeypatch.setattr(tf, "add_to_groups", lambda *a: sent.append(a))
    groups = [group("Beta")]
    texts = {"en-US": "notes", "fr-FR": "nouveautés"}
    tf.distribute(tf._Target(KEY, IOS, "app", groups), "2026.1", "1", texts)
    assert sent == [
        ("token", "b1", "en-US", "notes"),
        ("token", "b1", "fr-FR", "nouveautés"),
        ("token", "b1", "BETA_APPROVED", groups),
    ]


def test_changelog_prefers_command_output(tmp_path):
    command = [sys.executable, "-c", "print('notes for {version}')"]
    found = tf.changelogs(settings(tmp_path, changelogCommand=command), "2026.1")
    assert found == {"en-US": "notes for 2026.1"}


def test_changelog_falls_back_when_command_prints_nothing(tmp_path):
    command = [sys.executable, "-c", ""]
    found = tf.changelogs(settings(tmp_path, changelogCommand=command), "2026.1")
    assert found == {"en-US": "Version 2026.1."}


def test_changelog_stops_when_command_fails(tmp_path):
    command = [sys.executable, "-c", "raise SystemExit(3)"]
    with pytest.raises(SystemExit):
        tf.changelogs(settings(tmp_path, changelogCommand=command), "2026.1")


LOCALIZED = {"en-US": "Version {version}.", "fr-FR": "Édition {version}."}


def test_changelog_by_locale(tmp_path):
    found = settings(tmp_path, changelog={"_comment": "x", **LOCALIZED})
    tf.check_settings(found)
    assert tf.changelogs(found, "2026.1") == {
        "en-US": "Version 2026.1.",
        "fr-FR": "Édition 2026.1.",
    }


def test_changelog_command_runs_for_each_locale(tmp_path):
    code = "import sys; sys.argv[1] == 'en-US' and print('notes', *sys.argv[1:])"
    command = [sys.executable, "-c", code, "{locale}", "{version}"]
    found = settings(tmp_path, changelog=LOCALIZED, changelogCommand=command)
    tf.check_settings(found)
    assert tf.changelogs(found, "2026.1") == {
        "en-US": "notes en-US 2026.1",
        "fr-FR": "Édition 2026.1.",
    }


def test_changelog_locale_without_a_changelog(tmp_path):
    command = [sys.executable, "-c", "print('{locale}')"]
    found = settings(
        tmp_path,
        drop=[("asc", "testflight", "changelog")],
        changelogCommand=command,
        changelogLocale="fr-FR",
    )
    tf.check_settings(found)
    assert tf.changelogs(found, "2026.1") == {"fr-FR": "fr-FR"}


@pytest.mark.parametrize(
    "found",
    [
        {"changelog": {}},
        {"changelog": {"_comment": "x"}},
        {"changelog": {"en-US": "notes", "fr-FR": " "}},
        {"changelog": LOCALIZED, "changelogLocale": "en-US"},
        {"changelog": LOCALIZED, "changelogCommand": ["./notes.sh", "{version}"]},
    ],
)
def test_changelog_by_locale_rejects(found):
    with pytest.raises(SystemExit):
        tf.check_settings(settings(**found))


def test_unknown_changelog_locale_warns(monkeypatch):
    warned = []
    monkeypatch.setattr(tf.console, "warning", warned.append)
    tf.check_settings(settings(changelog={"en-US": "a", "fr": "b"}))
    assert len(warned) == 1 and warned[0].startswith("fr:")


def test_export_never_renumbers():
    assert tf.export_options(settings())["manageAppVersionAndBuildNumber"] is False


def test_upload_ignores_error_lines_when_altool_succeeds(tmp_path, monkeypatch):
    seen = []

    def run(args, **kwargs):
        seen.extend(args)
        return subprocess.CompletedProcess(args, 0, stdout="ERROR: resume file")

    monkeypatch.setattr(tf.subprocess, "run", run)
    tf.upload_package(tmp_path / "App.ipa", KEY)
    assert seen[seen.index("--p8-file-path") + 1] == str(KEY.path)
    assert seen[seen.index("--api-key") + 1] == "KID"


def test_upload_stops_when_altool_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(
        tf.subprocess,
        "run",
        lambda args, **kw: subprocess.CompletedProcess(args, 1, stdout="bad [tag]"),
    )
    with pytest.raises(SystemExit):
        tf.upload_package(tmp_path / "App.ipa", KEY)


def test_wait_survives_missing_processing_and_server_errors(monkeypatch, no_wait):
    left = responses(
        monkeypatch,
        {"data": []},
        _asc_api.ApiError("503", transient=True),
        build("PROCESSING"),
        build("VALID"),
        detail("PROCESSING"),
        build("VALID"),
        detail("READY_FOR_BETA_SUBMISSION"),
    )
    entry, state = tf.wait_for_build(TARGET, "2026.1", "1")
    assert (entry["id"], state) == ("b1", "READY_FOR_BETA_SUBMISSION")
    assert left == []


@pytest.mark.parametrize(
    "response",
    [build("INVALID"), build("FAILED"), _asc_api.ApiError("403", transient=False)],
)
def test_wait_stops(monkeypatch, no_wait, response):
    responses(monkeypatch, response)
    with pytest.raises(SystemExit):
        tf.wait_for_build(TARGET, "2026.1", "1")


def test_wait_times_out(monkeypatch, no_wait):
    monkeypatch.setattr(tf, "_WAIT_SECONDS", 0)
    responses(monkeypatch, {"data": []})
    with pytest.raises(SystemExit):
        tf.wait_for_build(TARGET, "2026.1", "1")


def test_external_group_is_submitted_for_review_first(calls):
    tf.add_to_groups("t", "b1", "READY_FOR_BETA_SUBMISSION", [group("Beta")])
    assert [path for _, path, _ in calls] == [
        "/v1/betaAppReviewSubmissions",
        "/v1/builds/b1/relationships/betaGroups",
    ]


@pytest.mark.parametrize(
    "state, groups, expected",
    [
        ("BETA_APPROVED", [group("Beta")], 1),
        ("READY_FOR_BETA_SUBMISSION", [group("Team", internal=True)], 1),
        ("READY_FOR_BETA_SUBMISSION", [group("Team", True, all_builds=True)], 0),
        ("READY_FOR_BETA_SUBMISSION", [], 0),
    ],
)
def test_review_is_not_submitted_when_not_needed(calls, state, groups, expected):
    tf.add_to_groups("t", "b1", state, groups)
    assert len(calls) == expected
    assert all("betaGroups" in path for _, path, _ in calls)


def test_missing_export_compliance_stops(calls):
    with pytest.raises(SystemExit):
        tf.add_to_groups("t", "b1", "MISSING_EXPORT_COMPLIANCE", [group("Beta")])
    assert calls == []


@pytest.mark.parametrize("locale, method", [("en-US", "PATCH"), ("fr-FR", "POST")])
def test_changelog_updates_or_creates(monkeypatch, locale, method):
    sent = []

    def request(m, token, path, body):
        sent.append(m)
        return {"data": [{"id": "l1", "attributes": {"locale": "en-US"}}]}

    monkeypatch.setattr(_asc_api, "_request", request)
    tf.set_changelog("t", "b1", locale, "notes")
    assert sent == ["GET", method]


def test_unknown_group_stops(monkeypatch):
    monkeypatch.setattr(_asc_api, "_request", lambda *a: {"data": [group("Beta")]})
    with pytest.raises(SystemExit):
        tf.find_groups("t", "app", ["Betas"])


def test_options_reach_the_commands(monkeypatch):
    from y2.__main__ import app

    seen = []
    record = lambda *args, **kwargs: seen.append((args, kwargs))
    monkeypatch.setattr(tf, "upload", record)
    monkeypatch.setattr(tf, "distribute_uploaded", record)
    for command in (
        "upload",
        "upload --dry-run --no-bump --key a --signing-key b --platform macos",
        "distribute 2026.5 658 --dry-run --key a --platform macos",
        "upload --platform amiga",
    ):
        with contextlib.suppress(SystemExit):
            app(f"asc testflight {command}")
    assert seen == [
        (
            (),
            {
                "platform": "ios",
                "dry_run": False,
                "bump": True,
                "key": None,
                "signing_key": None,
            },
        ),
        (
            (),
            {
                "platform": "macos",
                "dry_run": True,
                "bump": False,
                "key": "a",
                "signing_key": "b",
            },
        ),
        (("2026.5", "658"), {"platform": "macos", "dry_run": True, "key": "a"}),
    ]


@pytest.fixture
def run(tmp_path, monkeypatch, no_wait):
    """Run the whole command with everything outside the file system faked."""
    work, archives = tmp_path / "work", tmp_path / "Archives"
    work.mkdir()
    monkeypatch.setattr(tf, "_ARCHIVES", archives)
    monkeypatch.setattr(_settings, "load", lambda: settings(tmp_path))
    monkeypatch.setattr(tf, "mkdtemp", lambda prefix: work)
    monkeypatch.setattr(_asc_api, "api_key", lambda name: KEY)
    monkeypatch.setattr(_asc_api, "find_app_id", lambda token, bundle_id: "app")
    monkeypatch.setattr(tf, "check_platform", lambda *args: None)
    monkeypatch.setattr(tf, "build_exists", lambda *args: False)
    monkeypatch.setattr(tf, "archive_versions", lambda archive: ("2026.1", "1"))
    monkeypatch.setattr(tf, "upload_package", lambda *args: None)
    monkeypatch.setattr(tf, "distribute", lambda *args, **kwargs: None)

    def copy_project(project_dir, build_dir):
        copy = build_dir / "repo"
        copy.mkdir()
        return copy

    def archive_app(settings, platform, source_dir, build_dir, work_dir, signing):
        (work_dir / "app.xcarchive" / "dSYMs").mkdir(parents=True)
        (build_dir / "DerivedData").mkdir()
        (work_dir / "archive.log").touch()
        return work_dir / "app.xcarchive"

    def export_package(settings, platform, archive, work_dir, signing):
        (work_dir / "export").mkdir()
        (work_dir / "export" / "App.ipa").touch()
        return work_dir / "export" / "App.ipa"

    monkeypatch.setattr(tf, "copy_project", copy_project)
    monkeypatch.setattr(tf, "archive_app", archive_app)
    monkeypatch.setattr(tf, "export_package", export_package)

    def go(dry_run=False, bump=True, signing_key=None):
        tf.upload(
            platform="ios",
            dry_run=dry_run,
            bump=bump,
            key=None,
            signing_key=signing_key,
        )

    pbxproj = tmp_path / "App.xcodeproj" / "project.pbxproj"
    pbxproj.parent.mkdir()
    pbxproj.write_text("\n\tVERSION_BUILD = 1;\n\tVERSION_STORE = 2026.1;\n" * 2)
    go.pbxproj = pbxproj
    go.left = lambda: sorted(p.name for p in work.iterdir()) if work.exists() else []
    go.saved = lambda: [p.name for p in archives.glob("*/*.xcarchive")]
    go.archives = archives
    return go


def fail(*args, **kwargs):
    raise SystemExit(1)


def test_success_saves_the_archive_and_removes_the_rest(run):
    run()
    assert len(run.saved()) == 1
    assert run.left() == []


def test_failed_distribution_keeps_the_archive_ipa_and_logs(run, monkeypatch):
    monkeypatch.setattr(tf, "distribute", fail)
    with pytest.raises(SystemExit):
        run()
    assert len(run.saved()) == 1
    assert run.left() == ["archive.log", "export"]


def test_failed_upload_keeps_the_archive_ipa_and_logs(run, monkeypatch):
    monkeypatch.setattr(tf, "upload_package", fail)
    with pytest.raises(SystemExit):
        run()
    assert run.saved() == []
    assert run.left() == ["app.xcarchive", "archive.log", "export"]


@pytest.mark.parametrize("error", [SystemExit(1), KeyboardInterrupt()])
def test_failed_build_keeps_only_the_log(run, monkeypatch, error):
    def archive_app(settings, platform, source_dir, build_dir, work_dir, signing):
        (build_dir / "DerivedData").mkdir()
        (work_dir / "archive.log").touch()
        raise error

    monkeypatch.setattr(tf, "archive_app", archive_app)
    with pytest.raises(type(error)):
        run()
    assert run.left() == ["archive.log"]


def test_failed_copy_leaves_nothing(run, monkeypatch):
    def copy_project(project_dir, build_dir):
        (build_dir / "repo").mkdir()
        raise subprocess.CalledProcessError(1, "cp")

    monkeypatch.setattr(tf, "copy_project", copy_project)
    with pytest.raises(subprocess.CalledProcessError):
        run()
    assert run.left() == []


def test_dry_run_keeps_only_the_ipa(run):
    run(dry_run=True)
    assert run.saved() == []
    assert run.left() == ["export"]


def test_archive_that_cannot_be_saved_is_not_removed(run):
    run.archives.write_text("in the way")
    run()
    assert run.left() == ["app.xcarchive", "archive.log", "export"]


def test_upload_bumps_the_project(run):
    run()
    assert run.pbxproj.read_text().count("VERSION_BUILD = 2;") == 2


def test_bump_happens_even_if_distribution_fails(run, monkeypatch):
    monkeypatch.setattr(tf, "distribute", fail)
    with pytest.raises(SystemExit):
        run()
    assert "VERSION_BUILD = 2;" in run.pbxproj.read_text()


@pytest.mark.parametrize("options", [{"bump": False}, {"dry_run": True}])
def test_no_bump(run, options):
    run(**options)
    assert run.pbxproj.read_text().count("VERSION_BUILD = 1;") == 2


def test_failed_upload_does_not_bump(run, monkeypatch):
    monkeypatch.setattr(tf, "upload_package", fail)
    with pytest.raises(SystemExit):
        run()
    assert "VERSION_BUILD = 1;" in run.pbxproj.read_text()


def test_project_bumped_during_the_build_is_left_alone(run):
    text = run.pbxproj.read_text().replace("BUILD = 1;", "BUILD = 5;")
    run.pbxproj.write_text(text)
    run()
    assert run.pbxproj.read_text() == text


@pytest.mark.parametrize("content", [None, "\n\tVERSION_BUILD = 1;\n"])
def test_bump_problems_do_not_stop_distribution(run, monkeypatch, content):
    if content is None:
        run.pbxproj.unlink()
    else:
        run.pbxproj.write_text(content)
    distributed = []
    monkeypatch.setattr(tf, "distribute", lambda *a, **kw: distributed.append(1))
    run()
    assert distributed
