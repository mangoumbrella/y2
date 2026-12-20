import datetime
import os
import pathlib
import plistlib
import shutil
import subprocess
import time
from typing import NamedTuple

from y2 import _asc_api, _settings, iap_impl, xcode_impl
from y2._config import console, mkdtemp


_ARCHIVES = pathlib.Path.home() / "Library/Developer/Xcode/Archives"

_POLL_SECONDS = 30
_WAIT_SECONDS = 60 * 60

# externalBuildState values App Store Connect passes through on its own before a
# build can be submitted for beta review or tested.
_PENDING_STATES = ("PROCESSING", "IN_EXPORT_COMPLIANCE_REVIEW")


class Platform(NamedTuple):
    """What differs between the platforms an app can ship on."""

    option: str
    name: str
    destination: str
    # The type of file Xcode exports for App Store Connect.
    package: str
    asc: str
    crashlytics: str


PLATFORMS = {
    "ios": Platform("ios", "iOS", "generic/platform=iOS", "ipa", "IOS", "ios"),
    "macos": Platform(
        "macos", "macOS", "generic/platform=macOS", "pkg", "MAC_OS", "mac"
    ),
    # Crashlytics has no platform of its own for visionOS.
    "visionos": Platform(
        "visionos", "visionOS", "generic/platform=visionOS", "ipa", "VISION_OS", "ios"
    ),
}


class _Target(NamedTuple):
    """Where a build goes, and everything needed to put it there."""

    key: _asc_api.Key
    platform: Platform
    app_id: str
    groups: list[dict]


def _target(
    settings: _settings.Settings, platform: Platform, key: str | None
) -> _Target:
    check_settings(settings)
    resolved = _asc_api.api_key(key)
    token = _asc_api.bearer_token(resolved)
    app_id = _asc_api.find_app_id(token, settings.require("asc", "bundleId"))
    check_platform(token, app_id, platform)
    names = settings.get("asc", "testflight", "groups", default=[])
    return _Target(
        key=resolved,
        platform=platform,
        app_id=app_id,
        groups=find_groups(token, app_id, names),
    )


def distribute_uploaded(
    version: str, build: str, *, platform: str, dry_run: bool, key: str | None
) -> None:
    settings = _settings.load()
    target = _target(settings, PLATFORMS[platform], key)
    texts = changelogs(settings, version)
    if dry_run:
        _report_dry_run(version, build, target.groups, texts)
        return
    distribute(target, version, build, texts)


def upload(
    *,
    platform: str,
    dry_run: bool,
    bump: bool,
    key: str | None,
    signing_key: str | None,
) -> None:
    settings = _settings.load()
    # Everything that can be wrong before a long build is checked first.
    check_build_settings(settings)
    signing = signing_arguments(signing_key)
    crashlytics = crashlytics_paths(settings)
    target = _target(settings, PLATFORMS[platform], key)
    project_dir = settings.directory

    work_dir = mkdtemp(prefix="testflight.")
    source_root, source_dir = copy_project(project_dir, work_dir)
    archive = archive_app(settings, target.platform, source_dir, work_dir, signing)
    version, build = archive_versions(archive)
    console.print(f"Archived {version} ({build})")

    # The archive can outlast a token.
    token = _asc_api.bearer_token(target.key)
    if build_exists(token, target, version, build):
        console.fatal(
            f"{version} ({build}) is already on App Store Connect. Run `y2 asc bump`."
        )
    texts = changelogs(settings, version)
    package = export_package(settings, target.platform, archive, work_dir, signing)

    if dry_run:
        console.print(f"Exported {package}", markup=False)
        _report_dry_run(version, build, target.groups, texts)
        remove_build_files(source_root, work_dir)
        shutil.rmtree(archive, ignore_errors=True)
        _remove_logs(work_dir)
        return

    upload_package(package, target.key)
    # Right away, so that nothing that fails from here on can lose the dSYMs.
    saved_archive = save_archive(settings, archive)
    if bump:
        bump_build(settings, build)
    remove_build_files(source_root, work_dir)
    # Before waiting, so a build that never finishes processing still has
    # symbols, and after the upload, so a rejected one leaves none behind.
    if crashlytics:
        upload_symbols(*crashlytics, target.platform, saved_archive or archive)
    distribute(target, version, build, texts)
    if saved_archive:
        shutil.rmtree(work_dir, ignore_errors=True)


def bump_build(settings: _settings.Settings, uploaded: str) -> None:
    # The build is already uploaded, so nothing here may stop its distribution.
    try:
        project = settings.get_path("asc", "project") or next(
            settings.directory.glob("*.xcodeproj"), None
        )
        if project is None:
            console.warning("No Xcode project to bump, set asc.project in y2.json.")
            return
        current = xcode_impl.build_version(project)
        if current != uploaded:
            console.print(
                f"Not bumping, the project is at {current} and not {uploaded}."
            )
            return
        xcode_impl.bump(xcode_project=project)
    except (SystemExit, OSError) as error:
        console.warning(f"Could not bump the build number: {error}")
        return
    console.print(f"Bumped the project to {xcode_impl.build_version(project)}")


def save_archive(settings: _settings.Settings, archive: pathlib.Path) -> pathlib.Path | None:
    """Move the archive to where Xcode's Organizer lists it."""
    now = datetime.datetime.now()
    scheme = settings.require("asc", "scheme")
    directory = _ARCHIVES / f"{now:%Y-%m-%d}"
    target = directory / f"{scheme} {now:%Y-%m-%d %H.%M.%S}.xcarchive"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        shutil.move(archive, target)
    except OSError as error:
        # The build is already uploaded, so this must not stop its distribution.
        console.warning(f"Could not save the archive, it stays in {archive}: {error}")
        return None
    console.print(f"Saved the archive to {target}", markup=False)
    return target


def remove_build_files(source_root: pathlib.Path, work_dir: pathlib.Path) -> None:
    """Remove the parts of a run that take up gigabytes."""
    shutil.rmtree(source_root, ignore_errors=True)
    shutil.rmtree(work_dir / "DerivedData", ignore_errors=True)


def _remove_logs(work_dir: pathlib.Path) -> None:
    for log in work_dir.glob("*.log"):
        log.unlink()


def check_settings(settings: _settings.Settings) -> None:
    """What distributing a build needs."""
    settings.require("asc", "bundleId")
    section = settings.get("asc", "testflight", default={})
    if not (section.get("changelog") or section.get("changelogCommand")):
        console.fatal(
            "Set asc.testflight.changelog, changelogCommand or both in "
            f"{settings.path}."
        )
    check_changelog(section, changelog_fallbacks(settings))


def check_changelog(section: dict, fallbacks: dict[str, str]) -> None:
    """What would otherwise only show after the build, or reach testers."""
    for locale in fallbacks:
        if locale not in iap_impl.KNOWN_LOCALES:
            console.warning(f"{locale}: not a known App Store locale, sending anyway.")
    if not isinstance(section.get("changelog"), dict):
        return
    if not fallbacks:
        console.fatal("asc.testflight.changelog has no locales.")
    if "changelogLocale" in section:
        console.fatal(
            "Remove asc.testflight.changelogLocale, the changelog has its own locales."
        )
    command = section.get("changelogCommand")
    if command and not any("{locale}" in part for part in command):
        console.fatal(
            "Use {locale} in asc.testflight.changelogCommand, or every locale gets "
            "the same changelog."
        )
    empty = [locale for locale, text in fallbacks.items() if not text.strip()]
    if empty and not command:
        console.fatal(f"asc.testflight.changelog is empty for {', '.join(empty)}.")


def check_build_settings(settings: _settings.Settings) -> None:
    """What making a build needs on top of that."""
    for keys in (("asc", "scheme"), ("asc", "teamId")):
        settings.require(*keys)
    if not (settings.get("asc", "workspace") or settings.get("asc", "project")):
        console.fatal(f"Set asc.workspace or asc.project in {settings.path}.")
    if settings.get("asc", "testflight", "crashlytics"):
        for name in ("uploadSymbols", "googleServiceInfo"):
            settings.require("asc", "testflight", "crashlytics", name)


def signing_arguments(name: str | None) -> list[str]:
    """How xcodebuild gets certificates and profiles."""
    arguments = ["-allowProvisioningUpdates"]
    key = _asc_api.signing_key(name)
    if key is None:
        return arguments
    return arguments + [
        "-authenticationKeyPath",
        str(key.path),
        "-authenticationKeyID",
        key.key_id,
        "-authenticationKeyIssuerID",
        key.issuer_id,
    ]


def copy_project(
    project_dir: pathlib.Path, work_dir: pathlib.Path
) -> tuple[pathlib.Path, pathlib.Path]:
    """Copy the repository, so edits made during the build cannot leak into it.

    Returns the copy of the repository, and of the project inside it.
    """
    root = project_dir
    if not (root / ".git").exists() and (root.parent / ".git").exists():
        root = root.parent
    console.print(f"Copying {root} to {work_dir}", markup=False)
    subprocess.check_call(["cp", "-Rc", str(root), str(work_dir)])
    copy = work_dir / root.name
    return copy, copy / project_dir.relative_to(root)


def archive_app(
    settings: _settings.Settings,
    platform: Platform,
    source_dir: pathlib.Path,
    work_dir: pathlib.Path,
    signing: list[str],
) -> pathlib.Path:
    archive = work_dir / "app.xcarchive"
    container = "workspace" if settings.get("asc", "workspace") else "project"
    console.print("Archiving")
    _xcodebuild(
        [
            f"-{container}",
            settings.require("asc", container),
            "-scheme",
            settings.require("asc", "scheme"),
            "-destination",
            platform.destination,
            "-archivePath",
            str(archive),
            # Xcode would otherwise keep gigabytes for each temporary copy, where
            # `y2 clean` does not reach.
            "-derivedDataPath",
            str(work_dir / "DerivedData"),
            *signing,
            "archive",
        ],
        cwd=source_dir,
        log=work_dir / "archive.log",
    )
    return archive


def archive_versions(archive: pathlib.Path) -> tuple[str, str]:
    with open(archive / "Info.plist", "rb") as f:
        properties = plistlib.load(f).get("ApplicationProperties", {})
    try:
        return (
            properties["CFBundleShortVersionString"],
            properties["CFBundleVersion"],
        )
    except KeyError as error:
        console.fatal(f"{archive} has no {error}. Does the scheme build an app?")


def export_options(settings: _settings.Settings) -> dict:
    return {
        "method": "app-store-connect",
        "destination": "export",
        "signingStyle": "automatic",
        "teamID": settings.require("asc", "teamId"),
        "uploadSymbols": True,
        # Otherwise Xcode raises a build number it has seen before, and the
        # uploaded build no longer matches the project.
        "manageAppVersionAndBuildNumber": False,
    }


def export_package(
    settings: _settings.Settings,
    platform: Platform,
    archive: pathlib.Path,
    work_dir: pathlib.Path,
    signing: list[str],
) -> pathlib.Path:
    options = work_dir / "ExportOptions.plist"
    options.write_bytes(plistlib.dumps(export_options(settings)))
    output = work_dir / "export"
    console.print("Exporting")
    _xcodebuild(
        [
            "-exportArchive",
            "-archivePath",
            str(archive),
            "-exportOptionsPlist",
            str(options),
            "-exportPath",
            str(output),
            *signing,
        ],
        cwd=work_dir,
        log=work_dir / "export.log",
    )
    packages = sorted(output.glob(f"*.{platform.package}"))
    if len(packages) != 1:
        console.fatal(
            f"Expected one {platform.package} in {output}, found {len(packages)}."
        )
    return packages[0]


def _xcodebuild(args: list[str], cwd: pathlib.Path, log: pathlib.Path) -> None:
    with open(log, "wb") as f:
        result = subprocess.run(
            ["xcodebuild", *args], cwd=cwd, stdout=f, stderr=subprocess.STDOUT
        )
    if result.returncode == 0:
        return
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    errors = list(dict.fromkeys(line for line in lines if "error:" in line))
    console.print("\n".join(errors[-20:] or lines[-20:]), markup=False)
    console.fatal(f"xcodebuild failed. Full log: {log}")


def upload_package(package: pathlib.Path, key: _asc_api.Key) -> None:
    console.print("Uploading to App Store Connect")
    # Judged by the exit code alone: altool logs "ERROR:" lines on uploads that
    # succeed. The build appearing later is what confirms the upload.
    succeeded = _run_quietly(
        [
            "xcrun",
            "altool",
            "--upload-package",
            str(package),
            "--api-key",
            key.key_id,
            "--api-issuer",
            key.issuer_id,
            "--p8-file-path",
            str(key.path),
        ]
    )
    if not succeeded:
        console.fatal("altool failed. Check App Store Connect before uploading again.")


def crashlytics_paths(
    settings: _settings.Settings,
) -> tuple[pathlib.Path, pathlib.Path] | None:
    keys = ("asc", "testflight", "crashlytics")
    if not settings.get(*keys):
        return None
    binary = settings.get_path(*keys, "uploadSymbols")
    plist = settings.get_path(*keys, "googleServiceInfo")
    for path in (binary, plist):
        if not path.exists():
            console.fatal(f"Not found: {path}")
    return binary, plist


def upload_symbols(
    binary: pathlib.Path,
    plist: pathlib.Path,
    platform: Platform,
    archive: pathlib.Path,
) -> None:
    dsyms = archive / "dSYMs"
    console.print("Uploading symbols to Crashlytics")
    # The build is already uploaded, so a failure must not stop its distribution.
    if not _run_quietly(
        [str(binary), "-gsp", str(plist), "-p", platform.crashlytics, str(dsyms)]
    ):
        console.warning(f"Symbols were not uploaded. They are in {dsyms}")


def _run_quietly(args: list[str]) -> bool:
    """Run a command, showing its output only if it fails."""
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        console.print(result.stdout, markup=False)
    return result.returncode == 0


def changelog_fallbacks(settings: _settings.Settings) -> dict[str, str]:
    """The changelog in y2.json by locale, with every locale the build gets."""
    section = settings.get("asc", "testflight", default={})
    value = section.get("changelog", "")
    if isinstance(value, str):
        return {section.get("changelogLocale", "en-US"): value}
    return {locale: text for locale, text in value.items() if locale != "_comment"}


def changelogs(settings: _settings.Settings, version: str) -> dict[str, str]:
    """The text of the changelog by locale."""
    return {
        locale: _changelog(settings, version, locale, fallback)
        for locale, fallback in changelog_fallbacks(settings).items()
    }


def _changelog(
    settings: _settings.Settings, version: str, locale: str, fallback: str
) -> str:
    command = settings.get("asc", "testflight", "changelogCommand")
    if command:
        env = os.environ.copy()
        env["LC_ALL"] = env["LANG"] = "en_US.UTF-8"
        result = subprocess.run(
            [
                part.replace("{version}", version).replace("{locale}", locale)
                for part in command
            ],
            cwd=settings.directory,
            env=env,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            console.fatal(
                f"changelogCommand exited with {result.returncode} for {locale}."
            )
        if result.stdout.strip():
            return result.stdout.strip()
    text = fallback.replace("{version}", version).strip()
    if not text:
        console.fatal(
            f"changelogCommand printed nothing for {locale} and there is no changelog."
        )
    return text


def find_groups(token: str, app_id: str, names: list[str]) -> list[dict]:
    if not names:
        return []
    page = _asc_api.get(token, f"/v1/apps/{app_id}/betaGroups?limit=200")
    known = {group["attributes"]["name"]: group for group in page["data"]}
    missing = [name for name in names if name not in known]
    if missing:
        console.fatal(
            f"No beta group named {', '.join(missing)}.\n"
            f"Available: {', '.join(sorted(known)) or '(none)'}"
        )
    return [known[name] for name in names]


def check_platform(token: str, app_id: str, platform: Platform) -> None:
    # altool only says so once the build is made.
    path = f"/v1/apps/{app_id}/appStoreVersions?filter[platform]={platform.asc}&limit=1"
    if not _asc_api.get(token, path)["data"]:
        console.fatal(
            f"The app has no {platform.name} platform. Add it on App Store Connect."
        )


def build_exists(token: str, target: _Target, version: str, build: str) -> bool:
    path = build_path(target.app_id, target.platform, version, build)
    return bool(_asc_api.get(token, path)["data"])


def build_path(app_id: str, platform: Platform, version: str, build: str) -> str:
    return (
        f"/v1/builds?filter[app]={app_id}&filter[version]={build}"
        f"&filter[preReleaseVersion.version]={version}"
        f"&filter[preReleaseVersion.platform]={platform.asc}&limit=1"
    )


def ready_build(
    token: str, target: _Target, version: str, build: str
) -> tuple[dict, str] | None:
    """The build and its external state, or None while it is still processing."""
    path = build_path(target.app_id, target.platform, version, build)
    data = _asc_api.send("GET", token, path)["data"]
    if not data:
        return None
    entry = data[0]
    state = entry["attributes"]["processingState"]
    if state in ("FAILED", "INVALID"):
        console.fatal(
            f"App Store Connect marked {version} ({build}) {state}. "
            "The reason is in the email Apple sent."
        )
    if state != "VALID":
        return None
    detail = _asc_api.send("GET", token, f"/v1/builds/{entry['id']}/buildBetaDetail")
    external = detail["data"]["attributes"]["externalBuildState"]
    return None if external in _PENDING_STATES else (entry, external)


def wait_for_build(target: _Target, version: str, build: str) -> tuple[dict, str]:
    console.print(f"Waiting for {version} ({build}) to finish processing")
    deadline = time.monotonic() + _WAIT_SECONDS
    while True:
        # Tokens last 15 minutes and processing can take longer.
        token = _asc_api.bearer_token(target.key)
        try:
            ready = ready_build(token, target, version, build)
            if ready:
                return ready
        except _asc_api.ApiError as error:
            if not error.transient:
                console.fatal(str(error))
            console.warning(f"{error}, trying again")
        if time.monotonic() >= deadline:
            console.fatal(f"{version} ({build}) is still not ready.")
        time.sleep(_POLL_SECONDS)


def distribute(
    target: _Target, version: str, build: str, texts: dict[str, str]
) -> None:
    try:
        entry, external = wait_for_build(target, version, build)
        token = _asc_api.bearer_token(target.key)
        for locale, text in texts.items():
            set_changelog(token, entry["id"], locale, text)
            console.print(f"Set the {locale} changelog")
        add_to_groups(token, entry["id"], external, target.groups)
    except (SystemExit, KeyboardInterrupt):
        command = _resume_command(target.platform, version, build)
        console.print(f"To pick up from here:\n  {command}", markup=False)
        raise
    console.print(f"{version} ({build}) is on TestFlight")


def set_changelog(token: str, build_id: str, locale: str, text: str) -> None:
    page = _asc_api.get(
        token, f"/v1/builds/{build_id}/betaBuildLocalizations?limit=200"
    )
    for entry in page["data"]:
        if entry["attributes"]["locale"] == locale:
            _asc_api.patch(
                token,
                f"/v1/betaBuildLocalizations/{entry['id']}",
                {
                    "data": {
                        "type": "betaBuildLocalizations",
                        "id": entry["id"],
                        "attributes": {"whatsNew": text},
                    }
                },
            )
            return
    _asc_api.post(
        token,
        "/v1/betaBuildLocalizations",
        {
            "data": {
                "type": "betaBuildLocalizations",
                "attributes": {"locale": locale, "whatsNew": text},
                "relationships": {
                    "build": {"data": {"type": "builds", "id": build_id}}
                },
            }
        },
    )


def add_to_groups(
    token: str, build_id: str, external_state: str, groups: list[dict]
) -> None:
    # Groups with access to all builds already have this one, and App Store
    # Connect rejects adding it to them.
    addable = [g for g in groups if not g["attributes"].get("hasAccessToAllBuilds")]
    has_external = any(not g["attributes"]["isInternalGroup"] for g in addable)

    if addable and external_state == "MISSING_EXPORT_COMPLIANCE":
        console.fatal(
            "The build needs its export compliance answered on App Store Connect. "
            "Setting ITSAppUsesNonExemptEncryption in Info.plist avoids this."
        )
    if has_external and external_state == "READY_FOR_BETA_SUBMISSION":
        _asc_api.post(
            token,
            "/v1/betaAppReviewSubmissions",
            {
                "data": {
                    "type": "betaAppReviewSubmissions",
                    "relationships": {
                        "build": {"data": {"type": "builds", "id": build_id}}
                    },
                }
            },
        )
        console.print("Submitted for beta review")
    if addable:
        _asc_api.post(
            token,
            f"/v1/builds/{build_id}/relationships/betaGroups",
            {"data": [{"type": "betaGroups", "id": g["id"]} for g in addable]},
        )
        console.print(
            "Added to " + ", ".join(g["attributes"]["name"] for g in addable),
            markup=False,
        )


def _resume_command(platform: Platform, version: str, build: str) -> str:
    option = "" if platform.option == "ios" else f" --platform {platform.option}"
    return f"y2 asc testflight distribute {version} {build}{option}"


def _report_dry_run(
    version: str, build: str, groups: list[dict], texts: dict[str, str]
) -> None:
    names = ", ".join(g["attributes"]["name"] for g in groups) or "(none)"
    console.print(
        f"Dry run, nothing was sent.\nBuild: {version} ({build})\n"
        f"Groups: {names}",
        markup=False,
    )
    for locale, text in texts.items():
        console.print(f"Changelog ({locale}):\n{text}", markup=False)
