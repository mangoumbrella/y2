import hashlib
import pathlib
from typing import NamedTuple

from y2 import _asc_api, _image, _settings
from y2._config import console, print_lines, stop_for_problems
from y2.app_store_impl import approved, find_version, localizations


# The placement type of each slot. A slot is named like its option, and the name is
# also part of what identifies an image in the asset library.
_SLOTS = {
    "header": "PRODUCT_PAGE_HEADER_ASSET",
    "search-results": "APP_STORE_SEARCH_RESULTS_ASSET",
}

_UNUSABLE_STATES = ("AWAITING_UPLOAD", "FAILED", "REJECTED", "ARCHIVED")

_POLL_SECONDS = 5
_WAIT_SECONDS = 10 * 60


class _Asset(NamedTuple):
    path: pathlib.Path
    data: bytes
    # App Store Connect returns no checksum, so the name in the library has one.
    reference: str


def assets(
    version: str,
    *,
    header: str | None,
    search_results: str | None,
    platform: str,
    yes: bool,
    key: str | None,
) -> None:
    patterns = {"header": header, "search-results": search_results}
    patterns = {slot: pattern for slot, pattern in patterns.items() if pattern}
    if not patterns:
        console.fatal("Pass --header, --search-results or both.")
    target = find_version(_settings.load(), version, platform, key)
    languages = localizations(target.token, target.id)
    wanted = {
        slot: _find_assets(slot, pattern, sorted(languages))
        for slot, pattern in patterns.items()
    }
    _check_assets(target.token, wanted)

    changes = []
    for locale, localization in sorted(languages.items()):
        placements = _placements(target.token, localization["id"])
        for slot, found in wanted.items():
            if locale not in found:
                console.print(f"[dim]  {locale} {slot}: no file, left alone[/dim]")
                continue
            asset = found[locale]
            placement, before = placements.get(_SLOTS[slot], (None, None))
            if before == asset.reference:
                console.print(f"[dim]  {locale} {slot} unchanged[/dim]")
                continue
            changes.append((locale, slot, asset, placement))
            console.print(f"[yellow]~ {locale} {slot}[/yellow]")
            if placement:
                print_lines("-", "red", before)
            print_lines("+", "green", str(asset.path))

    if not changes:
        console.print("Nothing to do.")
        return
    if not approved(target, yes, "send these images"):
        return

    # Everything is uploaded and processed before a placement is touched, so that an
    # image App Store Connect rejects does not leave a slot empty.
    resolved = _asc_api.api_key(key)
    images = _upload_assets(resolved, target.app_id, [change[2] for change in changes])
    token = _asc_api.bearer_token(resolved)
    for locale, slot, asset, placement in changes:
        # A slot holds one image, so the old one has to go first.
        if placement:
            _asc_api.delete(token, f"/v1/appAssetLibraryPlacements/{placement}")
        _place(token, languages[locale]["id"], slot, images[asset.reference])
        console.print(f"updated [cyan]{locale}[/cyan] {slot}")


def _find_assets(slot: str, pattern: str, locales: list[str]) -> dict[str, _Asset]:
    """The image by locale. Only a pattern with {locale} may lack some."""
    loaded: dict[pathlib.Path, _Asset] = {}
    found = {}
    for locale in locales:
        path = pathlib.Path(pattern.replace("{locale}", locale)).expanduser()
        if path not in loaded:
            if not path.is_file():
                continue
            data = path.read_bytes()
            reference = f"{slot}-{hashlib.md5(data).hexdigest()}"
            loaded[path] = _Asset(path, data, reference)
        found[locale] = loaded[path]
    if not found:
        console.fatal(f"There is no {slot} image at {pattern}.")
    return found


def _check_assets(token: str, wanted: dict[str, dict[str, _Asset]]) -> None:
    """Hold the images against the rules that App Store Connect publishes."""
    page = _asc_api.get(
        token,
        "/v1/appAssetLibraryRefData?filter[placementTypes]=" + ",".join(_SLOTS.values()),
    )
    specs = [s for entry in page["data"] for s in entry["attributes"]["imageSpecs"]]
    problems = []
    for slot, found in wanted.items():
        accepted = [s for s in specs if _SLOTS[slot] in s["compatiblePlacementTypes"]]
        for asset in dict.fromkeys(found.values()):
            problems += [
                f"{asset.path}: {problem}" for problem in _problems(asset, slot, accepted)
            ]
    stop_for_problems(problems)


def _problems(asset: _Asset, slot: str, accepted: list[dict]) -> list[str]:
    info = _image.read(asset.data)
    if info is None:
        return ["not a PNG or JPEG image"]
    spec = next((s for s in accepted if _fits(info, s)), None)
    if spec is None:
        sizes = " or ".join(_size(s) for s in accepted)
        return [f"{info.width}x{info.height}, {slot} takes {sizes}"]
    problems = []
    if asset.path.suffix.lower() not in spec["fileExtensions"]:
        problems.append(f"has to be {', '.join(spec['fileExtensions'])}")
    if info.alpha and not spec["alphaAllowed"]:
        problems.append("has an alpha channel")
    if len(asset.data) > spec["maxFileSize"]:
        problems.append(f"over {spec['maxFileSize']} bytes")
    return problems


def _fits(info: _image.Info, spec: dict) -> bool:
    size = spec["dimensions"]
    across, down = map(int, spec["aspectRatio"].split(":"))
    return (
        size["minWidth"] <= info.width <= size["maxWidth"]
        and size["minHeight"] <= info.height <= size["maxHeight"]
        # The ratios are nominal: 21:9 stands for 3840x1646.
        and abs(info.width / info.height - across / down) < 0.01
    )


def _size(spec: dict) -> str:
    size = spec["dimensions"]
    smallest = f"{size['minWidth']}x{size['minHeight']}"
    largest = f"{size['maxWidth']}x{size['maxHeight']}"
    if smallest == largest:
        return smallest
    return f"{spec['aspectRatio']} from {smallest} to {largest}"


def _placements(token: str, localization_id: str) -> dict[str, tuple[str, str]]:
    """By placement type, the id and the name of the image or video in place."""
    found = _asc_api.get_with_related(
        token,
        f"/v1/appStoreVersionLocalizations/{localization_id}/placements"
        f"?filter[placementType]={','.join(_SLOTS.values())}"
        "&include=image,video&limit=200",
    )
    result = {}
    for entry, related in found:
        media = related.get("image") or related.get("video") or [{}]
        name = media[0].get("referenceName") or "(unnamed)"
        result[entry["attributes"]["placementType"]] = (entry["id"], name)
    return result


def _upload_assets(
    key: _asc_api.Key, app_id: str, wanted: list[_Asset]
) -> dict[str, str]:
    """The id of each image by its name, once App Store Connect has processed them."""
    token = _asc_api.bearer_token(key)
    library_id = _asc_api.get(token, f"/v1/apps/{app_id}/assetLibrary")["data"]["id"]
    page = _asc_api.get(
        token,
        f"/v1/appAssetLibraries/{library_id}/images"
        "?filter[category]=CREATIVE_ASSETS&sort=-createdDate&limit=200",
    )
    existing = {
        entry["attributes"].get("referenceName"): entry["id"]
        for entry in page["data"]
        if entry["attributes"]["state"] not in _UNUSABLE_STATES
    }
    images = {}
    for asset in dict.fromkeys(wanted):
        if asset.reference in existing:
            images[asset.reference] = existing[asset.reference]
            continue
        images[asset.reference] = _asc_api.create_file(
            # Tokens last 15 minutes, which many large images can outlast.
            _asc_api.bearer_token(key),
            "appAssetLibraryImages",
            asset.path.name,
            asset.data,
            attributes={
                "category": "CREATIVE_ASSETS",
                "referenceName": asset.reference,
            },
            relationships={
                "assetLibrary": {"data": {"type": "appAssetLibraries", "id": library_id}}
            },
        )
        console.print(f"uploaded {asset.path}")

    console.print("Waiting for App Store Connect to process the images")
    pending = {images[asset.reference]: asset for asset in wanted}
    _asc_api.poll(
        key,
        lambda token: _processed(token, pending),
        seconds=_WAIT_SECONDS,
        interval=_POLL_SECONDS,
        expired="The images are still being processed. Run this again later.",
    )
    return images


def _processed(token: str, pending: dict[str, _Asset]) -> bool | None:
    """True once none are left, or None. Drops those that are done from pending."""
    for image_id, asset in list(pending.items()):
        path = f"/v1/appAssetLibraryImages/{image_id}"
        attributes = _asc_api.send("GET", token, path)["data"]["attributes"]
        if attributes["state"] == "UPLOAD_COMPLETE":
            return None
        if attributes["state"] in _UNUSABLE_STATES:
            details = "".join(
                f"\n  {detail.get('code')}: {detail.get('description')}"
                for detail in attributes.get("stateDetails") or []
            )
            console.fatal(f"{asset.path} is {attributes['state']}.{details}")
        del pending[image_id]
    return True


def _place(token: str, localization_id: str, slot: str, image_id: str) -> None:
    _asc_api.post(
        token,
        "/v1/appAssetLibraryPlacements",
        {
            "data": {
                "type": "appAssetLibraryPlacements",
                "attributes": {"placementType": _SLOTS[slot]},
                "relationships": {
                    "image": {
                        "data": {"type": "appAssetLibraryImages", "id": image_id}
                    },
                    "appStoreVersionLocalization": {
                        "data": {
                            "type": "appStoreVersionLocalizations",
                            "id": localization_id,
                        }
                    },
                },
            }
        },
    )
