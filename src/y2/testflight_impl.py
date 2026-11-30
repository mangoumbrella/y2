import contextlib
import datetime
import os
import pathlib
import plistlib
import shutil
import subprocess
import tempfile
import time

from y2 import _asc_api, _settings, xcode_impl
from y2._config import console, mkdtemp


_ARCHIVES = pathlib.Path.home() / "Library/Developer/Xcode/Archives"

_POLL_SECONDS = 30
_WAIT_SECONDS = 60 * 60

# externalBuildState values App Store Connect passes through on its own before a
# build can be submitted for beta review or tested.
_PENDING_STATES = ("PROCESSING", "IN_EXPORT_COMPLIANCE_REVIEW")


def testflight(
    *,
    dry_run: bool,
    bump: bool,
    distribute_existing: tuple[str, str] | None,
    key_path: pathlib.Path | None,
) -> None:
    settings = _settings.load()
    check_settings(settings)
    project_dir = settings.directory
    locale = settings.get("xcode", "testflight", "changelogLocale", default="en-US")

    # Everything that can be wrong before a long build is checked first.
    token = _asc_api.bearer_token(key_path)
    app_id = _asc_api.find_app_id(token, settings.require("bundleId"))
    groups = find_groups(
        token, app_id, settings.get("xcode", "testflight", "groups", default=[])
    )
    crashlytics = crashlytics_paths(settings)

    if distribute_existing:
        version, build = distribute_existing
        text = changelog(settings, version)
        if dry_run:
            _report_dry_run(version, build, groups, text)
            return
        distribute(
            key_path, app_id, version, build, groups=groups, text=text, locale=locale
        )
        return

    work_dir = mkdtemp(prefix="testflight.")
    source_root, source_dir = copy_project(project_dir, work_dir)
    archive = archive_app(settings, source_dir, work_dir)
    version, build = archive_versions(archive)
    console.print(f"Archived {version} ({build})")

    # The archive can outlast a token.
    token = _asc_api.bearer_token(key_path)
    if build_exists(token, app_id, version, build):
        console.fatal(
            f"{version} ({build}) is already on App Store Connect. Run `y2 xcode bump`."
        )
    text = changelog(settings, version)
    ipa = export_ipa(settings, archive, work_dir)

    if dry_run:
        console.print(f"Exported {ipa}", markup=False)
        _report_dry_run(version, build, groups, text)
        remove_build_files(source_root, work_dir)
        shutil.rmtree(archive, ignore_errors=True)
        _remove_logs(work_dir)
        return

    upload_ipa(ipa, key_path)
    # Right away, so that nothing that fails from here on can lose the dSYMs.
    saved_archive = save_archive(settings, archive)
    if bump:
        bump_build(settings, build)
    remove_build_files(source_root, work_dir)
    # Before waiting, so a build that never finishes processing still has
    # symbols, and after the upload, so a rejected one leaves none behind.
    if crashlytics:
        upload_symbols(*crashlytics, saved_archive or archive)
    distribute(
        key_path, app_id, version, build, groups=groups, text=text, locale=locale
    )
    if saved_archive:
        shutil.rmtree(work_dir, ignore_errors=True)


def bump_build(settings: _settings.Settings, uploaded: str) -> None:
    # The build is already uploaded, so nothing here may stop its distribution.
    try:
        project = settings.get_path("xcode", "project") or next(
            settings.directory.glob("*.xcodeproj"), None
        )
        if project is None:
            console.warning("No Xcode project to bump, set xcode.project in y2.json.")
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
    scheme = settings.require("xcode", "scheme")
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
    for keys in (("bundleId",), ("xcode", "scheme"), ("xcode", "teamId")):
        settings.require(*keys)
    if not (settings.get("xcode", "workspace") or settings.get("xcode", "project")):
        console.fatal(f"Set xcode.workspace or xcode.project in {settings.path}.")
    # A wrong path would otherwise only show after the archive.
    signing_arguments(settings)
    section = settings.get("xcode", "testflight", default={})
    if not (section.get("changelog") or section.get("changelogCommand")):
        console.fatal(
            "Set xcode.testflight.changelog, changelogCommand or both in "
            f"{settings.path}."
        )
    if section.get("crashlytics"):
        for name in ("uploadSymbols", "googleServiceInfo"):
            settings.require("xcode", "testflight", "crashlytics", name)


def signing_arguments(settings: _settings.Settings) -> list[str]:
    """How xcodebuild gets certificates and profiles."""
    arguments = ["-allowProvisioningUpdates"]
    if not settings.get("xcode", "signingKey"):
        return arguments
    key_id = settings.require("xcode", "signingKey", "keyId")
    issuer_id = settings.require("xcode", "signingKey", "issuerId")
    settings.require("xcode", "signingKey", "path")
    path = settings.get_path("xcode", "signingKey", "path")
    if not path.is_file():
        console.fatal(f"Signing key not found: {path}")
    return arguments + [
        "-authenticationKeyPath",
        # xcodebuild runs in other directories, and accepts only absolute paths.
        str(path.resolve()),
        "-authenticationKeyID",
        key_id,
        "-authenticationKeyIssuerID",
        issuer_id,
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
    settings: _settings.Settings, source_dir: pathlib.Path, work_dir: pathlib.Path
) -> pathlib.Path:
    archive = work_dir / "app.xcarchive"
    container = "workspace" if settings.get("xcode", "workspace") else "project"
    console.print("Archiving")
    _xcodebuild(
        [
            f"-{container}",
            settings.require("xcode", container),
            "-scheme",
            settings.require("xcode", "scheme"),
            "-destination",
            "generic/platform=iOS",
            "-archivePath",
            str(archive),
            # Xcode would otherwise keep gigabytes for each temporary copy, where
            # `y2 clean` does not reach.
            "-derivedDataPath",
            str(work_dir / "DerivedData"),
            *signing_arguments(settings),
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
        "teamID": settings.require("xcode", "teamId"),
        "uploadSymbols": True,
        # Otherwise Xcode raises a build number it has seen before, and the
        # uploaded build no longer matches the project.
        "manageAppVersionAndBuildNumber": False,
    }


def export_ipa(
    settings: _settings.Settings, archive: pathlib.Path, work_dir: pathlib.Path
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
            *signing_arguments(settings),
        ],
        cwd=work_dir,
        log=work_dir / "export.log",
    )
    ipas = sorted(output.glob("*.ipa"))
    if len(ipas) != 1:
        console.fatal(f"Expected one ipa in {output}, found {len(ipas)}.")
    return ipas[0]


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


@contextlib.contextmanager
def _private_key_file(private_key: str):
    """altool only takes the key as a file or an argument, and arguments show in `ps`."""
    with tempfile.TemporaryDirectory(prefix="y2-key.") as directory:
        path = pathlib.Path(directory) / "key.p8"
        path.touch(mode=0o600)
        path.write_text(private_key, encoding="utf-8")
        yield path


def upload_ipa(ipa: pathlib.Path, key_path: pathlib.Path | None) -> None:
    key_id, issuer_id, private_key = _asc_api.load_credentials(key_path)
    console.print("Uploading to App Store Connect")
    with _private_key_file(private_key) as p8:
        # Judged by the exit code alone: altool logs "ERROR:" lines on uploads
        # that succeed. The build appearing later is what confirms the upload.
        succeeded = _run_quietly(
            [
                "xcrun",
                "altool",
                "--upload-package",
                str(ipa),
                "--api-key",
                key_id,
                "--api-issuer",
                issuer_id,
                "--p8-file-path",
                str(p8),
            ]
        )
    if not succeeded:
        console.fatal("altool failed. Check App Store Connect before uploading again.")


def crashlytics_paths(
    settings: _settings.Settings,
) -> tuple[pathlib.Path, pathlib.Path] | None:
    keys = ("xcode", "testflight", "crashlytics")
    if not settings.get(*keys):
        return None
    binary = settings.get_path(*keys, "uploadSymbols")
    plist = settings.get_path(*keys, "googleServiceInfo")
    for path in (binary, plist):
        if not path.exists():
            console.fatal(f"Not found: {path}")
    return binary, plist


def upload_symbols(
    binary: pathlib.Path, plist: pathlib.Path, archive: pathlib.Path
) -> None:
    dsyms = archive / "dSYMs"
    console.print("Uploading symbols to Crashlytics")
    # The build is already uploaded, so a failure must not stop its distribution.
    if not _run_quietly([str(binary), "-gsp", str(plist), "-p", "ios", str(dsyms)]):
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


def changelog(settings: _settings.Settings, version: str) -> str:
    section = settings.get("xcode", "testflight", default={})
    command = section.get("changelogCommand")
    if command:
        env = os.environ.copy()
        env["LC_ALL"] = env["LANG"] = "en_US.UTF-8"
        result = subprocess.run(
            [part.replace("{version}", version) for part in command],
            cwd=settings.directory,
            env=env,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            console.fatal(f"changelogCommand exited with {result.returncode}.")
        if result.stdout.strip():
            return result.stdout.strip()
    text = section.get("changelog", "").replace("{version}", version).strip()
    if not text:
        console.fatal("changelogCommand printed nothing and there is no changelog.")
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


def build_exists(token: str, app_id: str, version: str, build: str) -> bool:
    return bool(_asc_api.get(token, _build_path(app_id, version, build))["data"])


def _build_path(app_id: str, version: str, build: str) -> str:
    return (
        f"/v1/builds?filter[app]={app_id}&filter[version]={build}"
        f"&filter[preReleaseVersion.version]={version}"
        "&filter[preReleaseVersion.platform]=IOS&limit=1"
    )


def ready_build(
    token: str, app_id: str, version: str, build: str
) -> tuple[dict, str] | None:
    """The build and its external state, or None while it is still processing."""
    data = _asc_api.send("GET", token, _build_path(app_id, version, build))["data"]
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


def wait_for_build(
    key_path: pathlib.Path | None, app_id: str, version: str, build: str
) -> tuple[dict, str]:
    console.print(f"Waiting for {version} ({build}) to finish processing")
    deadline = time.monotonic() + _WAIT_SECONDS
    while True:
        # Tokens last 15 minutes and processing can take longer.
        token = _asc_api.bearer_token(key_path)
        try:
            ready = ready_build(token, app_id, version, build)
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
    key_path: pathlib.Path | None,
    app_id: str,
    version: str,
    build: str,
    *,
    groups: list[dict],
    text: str,
    locale: str,
) -> None:
    try:
        entry, external = wait_for_build(key_path, app_id, version, build)
        token = _asc_api.bearer_token(key_path)
        set_changelog(token, entry["id"], locale, text)
        console.print(f"Set the {locale} changelog")
        add_to_groups(token, entry["id"], external, groups)
    except (SystemExit, KeyboardInterrupt):
        console.print(
            f"To pick up from here:\n  {_resume_command(version, build)}", markup=False
        )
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


def _resume_command(version: str, build: str) -> str:
    return f"y2 xcode testflight --distribute {version} {build}"


def _report_dry_run(version: str, build: str, groups: list[dict], text: str) -> None:
    names = ", ".join(g["attributes"]["name"] for g in groups) or "(none)"
    console.print(
        f"Dry run, nothing was sent.\nBuild: {version} ({build})\n"
        f"Groups: {names}\nChangelog:\n{text}",
        markup=False,
    )
