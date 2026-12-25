import pathlib
from typing import NamedTuple

from y2 import _asc_api, _image, _settings
from y2._config import console, stop_for_problems
from y2.app_store_impl import approved, find_version, locale_folders, localizations


# The display type of each size, by platform. A size is written upright here and
# also stands for the image on its side.
_DISPLAYS = {
    "IOS": {
        "APP_IPHONE_67": [(1260, 2736), (1290, 2796), (1320, 2868)],
        "APP_IPHONE_65": [(1242, 2688), (1284, 2778)],
        "APP_IPHONE_61": [(1170, 2532), (1179, 2556), (1206, 2622)],
        "APP_IPHONE_58": [(1125, 2436)],
        "APP_IPHONE_55": [(1242, 2208)],
        "APP_IPHONE_47": [(750, 1334)],
        "APP_IPHONE_40": [(640, 1136)],
        "APP_IPHONE_35": [(640, 960)],
        "APP_IPAD_PRO_3GEN_129": [(2048, 2732), (2064, 2752)],
        "APP_IPAD_PRO_3GEN_11": [(1488, 2266), (1668, 2388), (1668, 2420)],
        "APP_IPAD_105": [(1668, 2224)],
        "APP_IPAD_97": [(1536, 2048)],
        "APP_WATCH_ULTRA": [(410, 502), (422, 514)],
        "APP_WATCH_SERIES_10": [(416, 496)],
        "APP_WATCH_SERIES_7": [(396, 484)],
        "APP_WATCH_SERIES_4": [(368, 448)],
        "APP_WATCH_SERIES_3": [(312, 390)],
    },
    "MAC_OS": {
        "APP_DESKTOP": [(800, 1280), (900, 1440), (1600, 2560), (1800, 2880)],
    },
    "VISION_OS": {
        "APP_APPLE_VISION_PRO": [(2160, 3840)],
    },
}

_EXTENSIONS = (".png", ".jpg", ".jpeg")

# App Store Connect takes no more in one set.
_SET_LIMIT = 10

_POLL_SECONDS = 5
_WAIT_SECONDS = 10 * 60


class _Shot(NamedTuple):
    """A screenshot in the directory."""

    path: pathlib.Path
    checksum: str


class _Remote(NamedTuple):
    """A screenshot on App Store Connect."""

    id: str
    # None for one that failed, so that it is never kept.
    checksum: str | None
    name: str


class _Set(NamedTuple):
    id: str | None
    shots: list[_Remote]


class _Change(NamedTuple):
    locale: str
    localization_id: str
    display: str
    wanted: list[_Shot]
    current: _Set


def screenshots(
    version: str, *, directory: pathlib.Path, platform: str, yes: bool, key: str | None
) -> None:
    target = find_version(_settings.load(), version, platform, key)
    languages = localizations(target.token, target.id)
    wanted = _find(directory, set(languages), target.platform.asc)

    changes = []
    for locale, displays in sorted(wanted.items()):
        localization_id = languages[locale]["id"]
        sets = _sets(target.token, localization_id)
        for display in sorted(set(sets) - set(displays)):
            console.print(f"[dim]  {locale} {display}: no files, left alone[/dim]")
        for display, shots in sorted(displays.items()):
            current = sets.get(display, _Set(None, []))
            before = [remote.checksum for remote in current.shots]
            after = [shot.checksum for shot in shots]
            if before == after:
                console.print(f"[dim]  {locale} {display} unchanged[/dim]")
                continue
            changes.append(_Change(locale, localization_id, display, shots, current))
            console.print(f"[yellow]~ {locale} {display}[/yellow]")
            for remote in current.shots:
                if remote.checksum not in after:
                    console.print(f"-     {remote.name}", style="red", markup=False)
            for position, shot in enumerate(shots, 1):
                sign, style = ("+", "green") if shot.checksum not in before else (" ", "dim")
                console.print(
                    f"{sign}  {position:2} {shot.path.name}", style=style, markup=False
                )

    if not changes:
        console.print("Nothing to do.")
        return
    if not approved(target, yes, "send these screenshots"):
        return

    resolved = _asc_api.api_key(key)
    pending = {}
    for change in changes:
        # Tokens last 15 minutes, which many large images can outlast.
        token = _asc_api.bearer_token(resolved)
        pending.update(_apply(token, change))
        console.print(f"updated [cyan]{change.locale}[/cyan] {change.display}")
    if pending:
        console.print("Waiting for App Store Connect to process the screenshots")
        _asc_api.poll(
            resolved,
            lambda token: _processed(token, pending),
            seconds=_WAIT_SECONDS,
            interval=_POLL_SECONDS,
            expired="The screenshots are still being processed. Check them later.",
        )


def _find(
    directory: pathlib.Path, on_store: set[str], platform: str
) -> dict[str, dict[str, list[_Shot]]]:
    """The screenshots by locale and display type, in the order of their names."""
    displays = {
        size: display for display, sizes in _DISPLAYS[platform].items() for size in sizes
    }
    found: dict[str, dict[str, list[_Shot]]] = {}
    problems: list[str] = []
    for folder in locale_folders(directory, on_store, problems):
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() not in _EXTENSIONS:
                continue
            data = path.read_bytes()
            info = _image.read(data)
            if info is None:
                problems.append(f"{path}: not a PNG or JPEG image")
                continue
            size = (min(info.width, info.height), max(info.width, info.height))
            if size not in displays:
                problems.append(
                    f"{path}: {info.width}x{info.height} is not a screenshot size y2 "
                    "knows"
                )
                continue
            shot = _Shot(path, _asc_api.checksum(data))
            found.setdefault(folder.name, {}).setdefault(displays[size], []).append(shot)
    for locale, by_display in found.items():
        for display, shots in by_display.items():
            if len(shots) > _SET_LIMIT:
                problems.append(
                    f"{locale} {display}: {len(shots)} screenshots, limit is {_SET_LIMIT}"
                )
            if len({shot.checksum for shot in shots}) < len(shots):
                problems.append(f"{locale} {display}: the same image more than once")
    stop_for_problems(problems)
    if not found:
        console.fatal(
            f"{directory} has no screenshots. It takes one folder per language, such "
            "as en-US, with the images in it."
        )
    return found


def _sets(token: str, localization_id: str) -> dict[str, _Set]:
    page = _asc_api.get(
        token,
        f"/v1/appStoreVersionLocalizations/{localization_id}/appScreenshotSets?limit=50",
    )
    result = {}
    for entry in page["data"]:
        shots = []
        for shot in _asc_api.get(
            token, f"/v1/appScreenshotSets/{entry['id']}/appScreenshots?limit=200"
        )["data"]:
            attributes = shot["attributes"]
            complete = _state(attributes) == "COMPLETE"
            shots.append(
                _Remote(
                    shot["id"],
                    attributes.get("sourceFileChecksum") if complete else None,
                    attributes.get("fileName") or "(unnamed)",
                )
            )
        result[entry["attributes"]["screenshotDisplayType"]] = _Set(entry["id"], shots)
    return result


def _apply(token: str, change: _Change) -> dict[str, _Shot]:
    """Make the set match, and return what was uploaded by id."""
    set_id = change.current.id
    if set_id is None:
        set_id = _asc_api.post(
            token,
            "/v1/appScreenshotSets",
            {
                "data": {
                    "type": "appScreenshotSets",
                    "attributes": {"screenshotDisplayType": change.display},
                    "relationships": {
                        "appStoreVersionLocalization": {
                            "data": {
                                "type": "appStoreVersionLocalizations",
                                "id": change.localization_id,
                            }
                        }
                    },
                }
            },
        )["data"]["id"]

    wanted = {shot.checksum for shot in change.wanted}
    kept: dict[str, str] = {}
    for remote in change.current.shots:
        if remote.checksum in wanted and remote.checksum not in kept:
            kept[remote.checksum] = remote.id
        else:
            _asc_api.delete(token, f"/v1/appScreenshots/{remote.id}")

    uploaded = {}
    ids = []
    for shot in change.wanted:
        id = kept.get(shot.checksum)
        if id is None:
            id = _asc_api.create_file(
                token,
                "appScreenshots",
                shot.path.name,
                shot.path.read_bytes(),
                relationships={
                    "appScreenshotSet": {
                        "data": {"type": "appScreenshotSets", "id": set_id}
                    }
                },
                committed={"sourceFileChecksum": shot.checksum},
            )
            uploaded[id] = shot
            console.print(f"uploaded {shot.path}")
        ids.append(id)

    # New ones go to the end, which is only right when nothing before them moved.
    if ids != list(kept.values()) + list(uploaded):
        _asc_api.patch(
            token,
            f"/v1/appScreenshotSets/{set_id}/relationships/appScreenshots",
            {"data": [{"type": "appScreenshots", "id": id} for id in ids]},
        )
    return uploaded


def _processed(token: str, pending: dict[str, _Shot]) -> bool | None:
    """True once none are left, or None. Drops those that are done from pending."""
    for id, shot in list(pending.items()):
        attributes = _asc_api.send("GET", token, f"/v1/appScreenshots/{id}")["data"][
            "attributes"
        ]
        state = _state(attributes)
        if state == "FAILED":
            details = "".join(
                f"\n  {error.get('code')}: {error.get('description')}"
                for error in attributes["assetDeliveryState"].get("errors") or []
            )
            console.fatal(f"App Store Connect could not take {shot.path}.{details}")
        if state != "COMPLETE":
            return None
        del pending[id]
    return True


def _state(attributes: dict) -> str | None:
    return (attributes.get("assetDeliveryState") or {}).get("state")
