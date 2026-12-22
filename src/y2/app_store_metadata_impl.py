import pathlib
from typing import NamedTuple

from y2 import _asc_api, _settings
from y2._config import console, normalized, print_lines, stop_for_problems
from y2.app_store_impl import (
    WHATS_NEW_LIMIT,
    approved,
    find_version,
    locale_folders,
    localizations,
)


class _Field(NamedTuple):
    # Either appStoreVersionLocalizations or appInfoLocalizations.
    resource: str
    attribute: str
    # App Store Connect rejects longer text.
    limit: int | None


_VERSION = "appStoreVersionLocalizations"
_APP_INFO = "appInfoLocalizations"

# By the name of the file without .txt, which is what fastlane calls them too.
_FIELDS = {
    "name": _Field(_APP_INFO, "name", 30),
    "subtitle": _Field(_APP_INFO, "subtitle", 30),
    "privacy_url": _Field(_APP_INFO, "privacyPolicyUrl", None),
    "description": _Field(_VERSION, "description", 4000),
    "keywords": _Field(_VERSION, "keywords", 100),
    "promotional_text": _Field(_VERSION, "promotionalText", 170),
    "release_notes": _Field(_VERSION, "whatsNew", WHATS_NEW_LIMIT),
    "marketing_url": _Field(_VERSION, "marketingUrl", None),
    "support_url": _Field(_VERSION, "supportUrl", None),
}

# The app info of a version that is live. One that can be edited has another state.
_LIVE_STATES = ("READY_FOR_DISTRIBUTION", "REPLACED_WITH_NEW_INFO")


def metadata(
    version: str, *, directory: pathlib.Path, platform: str, yes: bool, key: str | None
) -> None:
    target = find_version(_settings.load(), version, platform, key)
    current = {
        _VERSION: localizations(target.token, target.id),
        _APP_INFO: _app_info_localizations(target.token, target.app_id),
    }
    texts = _read(directory, set(current[_VERSION]))

    updates: dict[tuple[str, str], dict[str, str]] = {}
    for locale, fields in sorted(texts.items()):
        for name, text in fields.items():
            field = _FIELDS[name]
            entry = current[field.resource].get(locale)
            if entry is None:
                console.fatal(
                    f"{locale} has no app information on App Store Connect, nothing "
                    "was sent."
                )
            before = normalized(entry["attributes"].get(field.attribute) or "")
            if before == text:
                continue
            updates.setdefault((field.resource, entry["id"]), {})[field.attribute] = text
            console.print(f"[yellow]~ {locale} {name}[/yellow]")
            print_lines("-", "red", before)
            print_lines("+", "green", text)

    if not updates:
        console.print("Nothing to do.")
        return
    if not approved(target, yes, "send these changes"):
        return

    for (resource, id), attributes in updates.items():
        _asc_api.patch(
            target.token,
            f"/v1/{resource}/{id}",
            {"data": {"type": resource, "id": id, "attributes": attributes}},
        )
    console.print(f"Updated {sum(map(len, updates.values()))} text(s).")


def _read(directory: pathlib.Path, on_store: set[str]) -> dict[str, dict[str, str]]:
    """The text by locale and field, checked. A file with no text is left out."""
    texts = {}
    problems: list[str] = []
    for folder in locale_folders(directory, on_store, problems):
        fields = {}
        for name, field in _FIELDS.items():
            path = folder / f"{name}.txt"
            if not path.is_file():
                continue
            text = normalized(path.read_text(encoding="utf-8"))
            if field.limit and len(text) > field.limit:
                problems.append(
                    f"{path}: {len(text)} characters, limit is {field.limit}"
                )
            if text:
                fields[name] = text
        if fields:
            texts[folder.name] = fields
    stop_for_problems(problems)
    if not texts:
        console.fatal(
            f"{directory} has no text. It takes one folder per language, such as "
            f"en-US, with files such as description.txt."
        )
    return texts


def _app_info_localizations(token: str, app_id: str) -> dict[str, dict]:
    infos = _asc_api.get(token, f"/v1/apps/{app_id}/appInfos?limit=200")["data"]
    if not infos:
        return {}
    # With a new version in preparation there are two, and the live one is locked.
    editable = [i for i in infos if i["attributes"].get("state") not in _LIVE_STATES]
    info = (editable or infos)[0]
    page = _asc_api.get(
        token, f"/v1/appInfos/{info['id']}/appInfoLocalizations?limit=200"
    )
    return {entry["attributes"]["locale"]: entry for entry in page["data"]}
