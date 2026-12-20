import json
import pathlib
from typing import NamedTuple
import urllib.parse

from y2 import _asc_api, _settings
from y2._config import console


class Submission(NamedTuple):
    kind: str
    id: str
    build: str
    attributes: dict

    @property
    def created(self) -> str:
        return self.attributes["createdDate"]

    @property
    def folder(self) -> str:
        # Windows allows no colons in a name.
        return f"{self.created[:19].replace(':', '')}-{self.kind}-{self.id}"


# How the resources of each kind are named, in the order they are asked for.
_RESOURCES = {
    "crash": "betaFeedbackCrashSubmissions",
    "screenshot": "betaFeedbackScreenshotSubmissions",
}


def feedback(*, output: pathlib.Path | None, limit: int, key: str | None) -> None:
    if not 1 <= limit <= 200:
        console.fatal("--limit must be from 1 to 200.")
    settings = _settings.load()
    token = _asc_api.bearer_token(_asc_api.api_key(key))
    app_id = _asc_api.find_app_id(token, settings.require("asc", "bundleId"))
    submissions = find_submissions(token, app_id, limit)
    if not submissions:
        console.print("No feedback.")
    for submission in submissions:
        console.print(describe(submission), markup=False)
        if output:
            folder = save(token, submission, output)
            console.print(f"  Saved to {folder}", markup=False)


def find_submissions(token: str, app_id: str, limit: int) -> list[Submission]:
    """The newest feedback of both kinds, newest first."""
    found = []
    for kind, resource in _RESOURCES.items():
        page = _asc_api.get(
            token,
            f"/v1/apps/{app_id}/{resource}"
            f"?limit={limit}&sort=-createdDate&include=build",
        )
        builds = {
            entry["id"]: entry["attributes"]["version"]
            for entry in page.get("included", [])
            if entry["type"] == "builds"
        }
        for entry in page["data"]:
            build = entry.get("relationships", {}).get("build", {}).get("data") or {}
            found.append(
                Submission(
                    kind,
                    entry["id"],
                    builds.get(build.get("id"), "?"),
                    entry["attributes"],
                )
            )
    return sorted(found, key=lambda s: s.created, reverse=True)[:limit]


def describe(submission: Submission) -> str:
    attributes = submission.attributes
    line = (
        f"{submission.created}  {submission.kind}  build {submission.build}  "
        f"{attributes.get('deviceModel')}, "
        f"{attributes.get('appPlatform')} {attributes.get('osVersion')}"
    )
    comment = (attributes.get("comment") or "").strip()
    return "\n  ".join([line, *comment.splitlines()])


def save(token: str, submission: Submission, output: pathlib.Path) -> pathlib.Path:
    folder = output / submission.folder
    folder.mkdir(parents=True, exist_ok=True)
    # Who sent it stays on App Store Connect, and the links to images expire.
    details = {
        name: value
        for name, value in submission.attributes.items()
        if name not in ("email", "screenshots")
    }
    (folder / "feedback.json").write_text(
        json.dumps(
            {"kind": submission.kind, "build": submission.build, **details},
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    if submission.kind == "crash":
        _save_crash_log(token, submission, folder)
    for number, image in enumerate(submission.attributes.get("screenshots") or [], 1):
        suffix = pathlib.PurePosixPath(urllib.parse.urlsplit(image["url"]).path).suffix
        try:
            data = _asc_api.download(image["url"])
        except _asc_api.ApiError as error:
            console.print(f"  Screenshot {number} not saved: {error}", markup=False)
            continue
        (folder / f"screenshot-{number}{suffix or '.jpg'}").write_bytes(data)
    return folder


def _save_crash_log(token: str, submission: Submission, folder: pathlib.Path) -> None:
    path = f"/v1/{_RESOURCES['crash']}/{submission.id}/crashLog"
    try:
        entry = _asc_api.send("GET", token, path).get("data") or {}
    except _asc_api.ApiError as error:
        console.print(f"  Crash log not saved: {error}", markup=False)
        return
    text = entry.get("attributes", {}).get("logText")
    if not text:
        console.print("  No crash log yet")
        return
    # Xcode opens both formats, but tells them apart by their names.
    name = "crash.ips" if text.lstrip().startswith("{") else "crash.crash"
    (folder / name).write_text(text, encoding="utf-8")
