import json
import pathlib
import sys
from typing import NamedTuple

from y2 import _asc_api, _settings, iap_impl, testflight_impl
from y2._config import console, normalized, print_lines, stop_for_problems


# App Store Connect rejects longer text.
WHATS_NEW_LIMIT = 4000

_EDITABLE_STATES = (
    "PREPARE_FOR_SUBMISSION",
    "DEVELOPER_REJECTED",
    "REJECTED",
    "METADATA_REJECTED",
    "INVALID_BINARY",
    # Added to a submission that was not sent.
    "READY_FOR_REVIEW",
)

# A version in any other state is in the way of a new one.
_RELEASED_STATES = ("READY_FOR_DISTRIBUTION", "REPLACED_WITH_NEW_VERSION")

# Included localizations are cut off at a lower number by default. 50 is the most
# App Store Connect allows.
_ALL_LOCALES = "limit[appStoreVersionLocalizations]=50"

_RELEASES = {
    "AFTER_APPROVAL": "goes live as soon as it is approved",
    "MANUAL": "waits for you to release it once approved",
    "SCHEDULED": "goes live on its scheduled date once approved",
}


class Version(NamedTuple):
    token: str
    app_id: str
    platform: testflight_impl.Platform
    name: str
    id: str
    attributes: dict

    @property
    def state(self) -> str:
        return self.attributes.get("appVersionState", "")


def status(*, platform: str, key: str | None) -> None:
    token, app_id = _asc_api.connect(_settings.load(), key)
    asc = testflight_impl.PLATFORMS[platform].asc

    console.print("App Store versions")
    versions = _asc_api.get_with_related(
        token,
        f"/v1/apps/{app_id}/appStoreVersions?filter[platform]={asc}&limit=3"
        f"&include=build,appStoreVersionLocalizations&{_ALL_LOCALES}",
    )
    for entry, related in versions:
        attributes = entry["attributes"]
        build = next((build["version"] for build in related["build"]), None)
        locales = sorted(e["locale"] for e in related["appStoreVersionLocalizations"])
        console.print(
            f"  [cyan]{attributes['versionString']}[/cyan] "
            f"{attributes.get('appVersionState')} build={build} "
            f"release={attributes.get('releaseType')} locales={', '.join(locales)}"
        )
    if not versions:
        console.print("  (none)")

    console.print("TestFlight builds")
    builds = _asc_api.get_with_related(
        token,
        f"/v1/builds?filter[app]={app_id}&filter[preReleaseVersion.platform]={asc}"
        "&sort=-uploadedDate&limit=3&include=preReleaseVersion,buildBetaDetail",
    )
    for entry, related in builds:
        attributes = entry["attributes"]
        version = related["preReleaseVersion"][0]["version"]
        state = attributes["processingState"]
        if state == "VALID" and related["buildBetaDetail"]:
            state = related["buildBetaDetail"][0]["externalBuildState"]
        console.print(
            f"  [cyan]{version} ({attributes['version']})[/cyan] {state} "
            f"uploaded={attributes['uploadedDate'][:10]}{_usage(token, entry['id'])}"
        )
    if not builds:
        console.print("  (none)")


def create(version: str, *, platform: str, yes: bool, key: str | None) -> None:
    token, app_id = _asc_api.connect(_settings.load(), key)
    found_platform = testflight_impl.PLATFORMS[platform]
    versions = [
        entry["attributes"]
        for entry in _asc_api.get(
            token,
            f"/v1/apps/{app_id}/appStoreVersions"
            f"?filter[platform]={found_platform.asc}&limit=200",
        )["data"]
    ]
    for attributes in versions:
        name, state = attributes["versionString"], attributes.get("appVersionState")
        if name == version:
            console.print(f"{version} already exists, it is {state}. Nothing to do.")
            return
        if state not in _RELEASED_STATES:
            console.fatal(
                f"{name} is {state}. App Store Connect takes a new version only once "
                "that one is released."
            )

    attributes = {"platform": found_platform.asc, "versionString": version}
    console.print(f"[green]+ {found_platform.name} {version}[/green]")
    if versions:
        previous = versions[0]
        release = previous.get("releaseType")
        # The date of a scheduled release belongs to that version alone.
        if release in ("AFTER_APPROVAL", "MANUAL"):
            attributes["releaseType"] = release
            console.print(f"  release: {_RELEASES[release]}")
        if previous.get("copyright"):
            attributes["copyright"] = previous["copyright"]
            console.print(f"  copyright: {previous['copyright']}", markup=False)
    if not yes:
        console.print("Dry run. Re-run with [cyan]--yes[/cyan] to create this version.")
        return

    created = _asc_api.post(
        token,
        "/v1/appStoreVersions",
        {
            "data": {
                "type": "appStoreVersions",
                "attributes": attributes,
                "relationships": {"app": {"data": {"type": "apps", "id": app_id}}},
            }
        },
    )["data"]
    locales = sorted(localizations(token, created["id"]))
    console.print(f"Created {version} with: {', '.join(locales) or 'no languages'}")


def whats_new(
    version: str, *, file: pathlib.Path, platform: str, yes: bool, key: str | None
) -> None:
    texts = whats_new_texts(file)
    target = find_version(_settings.load(), version, platform, key)
    current = localizations(target.token, target.id)

    missing = sorted(set(texts) - set(current))
    if missing:
        console.fatal(
            f"{version} has no {', '.join(missing)} on App Store Connect, nothing was "
            "sent. Add the language there, or leave it out."
        )
    untouched = sorted(set(current) - set(texts))
    if untouched:
        console.print(f"[dim]no new text for: {', '.join(untouched)}[/dim]")

    updates = []
    for locale, text in sorted(texts.items()):
        before = _whats_new(current[locale]["attributes"])
        if before == text:
            console.print(f"[dim]  {locale} unchanged[/dim]")
            continue
        updates.append(locale)
        console.print(f"[yellow]~ {locale}[/yellow]")
        print_lines("-", "red", before)
        print_lines("+", "green", text)

    if not updates:
        console.print("Nothing to do.")
        return
    if not approved(target, yes, "send these changes"):
        return

    for locale in updates:
        localization_id = current[locale]["id"]
        _asc_api.patch(
            target.token,
            f"/v1/appStoreVersionLocalizations/{localization_id}",
            {
                "data": {
                    "type": "appStoreVersionLocalizations",
                    "id": localization_id,
                    "attributes": {"whatsNew": texts[locale]},
                }
            },
        )
        console.print(f"updated [cyan]{locale}[/cyan]")


def attach(
    version: str, build: str, *, platform: str, yes: bool, key: str | None
) -> None:
    target = find_version(_settings.load(), version, platform, key)
    found = _asc_api.get(
        target.token,
        testflight_impl.build_path(target.app_id, target.platform, version, build),
    )["data"]
    if not found:
        console.fatal(f"There is no build {version} ({build}) on App Store Connect.")
    attributes = found[0]["attributes"]
    if attributes["processingState"] != "VALID":
        console.fatal(f"{version} ({build}) is {attributes['processingState']}.")
    if attributes.get("expired"):
        console.fatal(f"{version} ({build}) has expired.")

    attached = _attached_build(target.token, target.id)
    if attached and attached["id"] == found[0]["id"]:
        console.print(f"Build {build} is already attached. Nothing to do.")
        return
    before = attached["attributes"]["version"] if attached else "none"
    console.print(f"build: [red]{before}[/red] to [green]{build}[/green]")
    if not approved(target, yes, "attach this build"):
        return
    _asc_api.patch(
        target.token,
        f"/v1/appStoreVersions/{target.id}/relationships/build",
        {"data": {"type": "builds", "id": found[0]["id"]}},
    )
    console.print(f"Attached build {build}.")


def submit(version: str, *, platform: str, yes: bool, key: str | None) -> None:
    target = find_version(_settings.load(), version, platform, key)
    if target.state not in _EDITABLE_STATES:
        console.fatal(f"{version} cannot be submitted, it is {target.state}.")
    build = _attached_build(target.token, target.id)
    if build is None:
        console.fatal(f"{version} has no build. Run `y2 asc app-store attach`.")
    console.print(f"build: {build['attributes']['version']}")
    _warn_about_whats_new(target)
    submission_id, has_version = _open_submission(target)
    release = target.attributes.get("releaseType")
    console.print(f"release: {_RELEASES.get(release, release)}")
    if not approved(target, yes, "submit this version for App Store review"):
        return

    if submission_id is None:
        submission_id = _asc_api.post(
            target.token,
            "/v1/reviewSubmissions",
            {
                "data": {
                    "type": "reviewSubmissions",
                    "attributes": {"platform": target.platform.asc},
                    "relationships": {
                        "app": {"data": {"type": "apps", "id": target.app_id}}
                    },
                }
            },
        )["data"]["id"]
    if not has_version:
        _asc_api.post(
            target.token,
            "/v1/reviewSubmissionItems",
            {
                "data": {
                    "type": "reviewSubmissionItems",
                    "relationships": {
                        "reviewSubmission": {
                            "data": {"type": "reviewSubmissions", "id": submission_id}
                        },
                        "appStoreVersion": {
                            "data": {"type": "appStoreVersions", "id": target.id}
                        },
                    },
                }
            },
        )
    _asc_api.patch(
        target.token,
        f"/v1/reviewSubmissions/{submission_id}",
        {
            "data": {
                "type": "reviewSubmissions",
                "id": submission_id,
                "attributes": {"submitted": True},
            }
        },
    )
    console.print("Submitted for review.")


def whats_new_texts(file: pathlib.Path) -> dict[str, str]:
    """The text by locale, checked."""
    name = "standard input" if str(file) == "-" else str(file)
    try:
        content = sys.stdin.buffer.read() if str(file) == "-" else file.read_bytes()
        data = json.loads(content)
    except OSError as e:
        console.fatal(f"Could not read {name}: {e.strerror}.")
    except ValueError as e:
        console.fatal(f"{name} is not valid JSON: {e}")
    if (
        not isinstance(data, dict)
        or not data
        or not all(isinstance(text, str) for text in data.values())
    ):
        console.fatal(f"{name} must be an object of strings keyed by locale.")

    texts = {locale: normalized(text) for locale, text in data.items()}
    problems = []
    for locale, text in texts.items():
        if locale not in iap_impl.KNOWN_LOCALES:
            console.warning(f"{locale}: not a known App Store locale.")
        if not text:
            problems.append(f"{locale}: there is no text")
        elif len(text) > WHATS_NEW_LIMIT:
            problems.append(
                f"{locale}: text is {len(text)} characters, limit is {WHATS_NEW_LIMIT}"
            )
    stop_for_problems(problems)
    return texts


def find_version(
    settings: _settings.Settings, version: str, platform: str, key: str | None
) -> Version:
    token, app_id = _asc_api.connect(settings, key)
    found_platform = testflight_impl.PLATFORMS[platform]
    found = _asc_api.get(
        token,
        f"/v1/apps/{app_id}/appStoreVersions?filter[versionString]={version}"
        f"&filter[platform]={found_platform.asc}&limit=1",
    )["data"]
    if not found:
        console.fatal(
            f"There is no {found_platform.name} version {version} on App Store "
            "Connect. Run `y2 asc app-store create`."
        )
    target = Version(
        token, app_id, found_platform, version, found[0]["id"], found[0]["attributes"]
    )
    console.print(f"[cyan]{version}[/cyan] state={target.state}")
    return target


def approved(target: Version, yes: bool, action: str) -> bool:
    """Whether to send anything, after saying what stands in the way."""
    if target.state not in _EDITABLE_STATES:
        console.warning(f"App Store Connect may refuse, {target.name} is {target.state}.")
    if not yes:
        console.print(f"Dry run. Re-run with [cyan]--yes[/cyan] to {action}.")
    return yes


def _attached_build(token: str, version_id: str) -> dict | None:
    return _asc_api.get(token, f"/v1/appStoreVersions/{version_id}/build").get("data")


def localizations(token: str, version_id: str) -> dict[str, dict]:
    page = _asc_api.get(
        token,
        f"/v1/appStoreVersions/{version_id}/appStoreVersionLocalizations?limit=200",
    )
    return {entry["attributes"]["locale"]: entry for entry in page["data"]}


def locale_folders(
    directory: pathlib.Path, on_store: set[str], problems: list[str]
) -> list[pathlib.Path]:
    """The folders of a directory that are named after a language of the version."""
    if not directory.is_dir():
        console.fatal(f"{directory} is not a directory.")
    found = []
    for folder in sorted(path for path in directory.iterdir() if path.is_dir()):
        if folder.name in on_store:
            found.append(folder)
        # Other folders are not about a language, such as review_information.
        elif folder.name in iap_impl.KNOWN_LOCALES:
            problems.append(
                f"{folder.name}: not a language of this version on App Store Connect"
            )
    untouched = sorted(on_store - {folder.name for folder in found})
    if untouched:
        console.print(f"[dim]no folder for: {', '.join(untouched)}[/dim]")
    return found


def _warn_about_whats_new(target: Version) -> None:
    """Catch text that App Store Connect carried over from the last version."""
    versions = _asc_api.get_with_related(
        target.token,
        f"/v1/apps/{target.app_id}/appStoreVersions"
        f"?filter[platform]={target.platform.asc}&limit=2"
        f"&include=appStoreVersionLocalizations&{_ALL_LOCALES}",
    )
    previous = next((v for v in versions if v[0]["id"] != target.id), None)
    if previous is None:
        # The first version of an app has no What's New.
        return
    entry, related = previous
    name = entry["attributes"]["versionString"]
    before = {
        attributes["locale"]: _whats_new(attributes)
        for attributes in related["appStoreVersionLocalizations"]
    }
    for locale, localization in sorted(
        localizations(target.token, target.id).items()
    ):
        text = _whats_new(localization["attributes"])
        if not text:
            console.warning(f"{locale}: What's New is empty.")
        elif text == before.get(locale):
            console.warning(f"{locale}: What's New is the same as in {name}.")


def _open_submission(target: Version) -> tuple[str | None, bool]:
    """A submission that was not sent, and whether the version is already in it."""
    submissions = _asc_api.get(
        target.token,
        f"/v1/reviewSubmissions?filter[app]={target.app_id}"
        f"&filter[platform]={target.platform.asc}&limit=200",
    )["data"]
    for entry in submissions:
        state = entry["attributes"]["state"]
        if state == "COMPLETE":
            continue
        if state == "READY_FOR_REVIEW":
            versions = _submission_versions(target.token, entry["id"])
            if versions in ([], [target.id]):
                return entry["id"], bool(versions)
        console.fatal(
            f"Another submission is {state}. Finish or cancel it on App Store Connect."
        )
    return None, False


def _submission_versions(token: str, submission_id: str) -> list[str | None]:
    """The version in each item, None for an item that is something else."""
    page = _asc_api.get(
        token,
        f"/v1/reviewSubmissions/{submission_id}/items?include=appStoreVersion&limit=200",
    )
    versions = []
    for entry in page["data"]:
        data = entry.get("relationships", {}).get("appStoreVersion", {}).get("data")
        versions.append(data["id"] if data else None)
    return versions


def _usage(token: str, build_id: str) -> str:
    page = _asc_api.get(token, f"/v1/builds/{build_id}/metrics/betaBuildUsages")
    points = [p["values"] for entry in page["data"] for p in entry["dataPoints"]]
    return "".join(
        f" {label}={sum(point.get(name) or 0 for point in points)}"
        for label, name in (
            ("installs", "installCount"),
            ("sessions", "sessionCount"),
            ("crashes", "crashCount"),
        )
    )


def _whats_new(attributes: dict) -> str:
    return normalized(attributes.get("whatsNew") or "")
