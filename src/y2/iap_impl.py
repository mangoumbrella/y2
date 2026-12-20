import hashlib
import json
import pathlib

from y2 import _settings
from y2._asc_api import (
    api_key,
    bearer_token,
    delete,
    find_app_id,
    get,
    patch,
    post,
    upload,
)
from y2._config import console, normalized, print_lines


# App Store Connect rejects longer values.
_NAME_LIMIT = 30
_DESCRIPTION_LIMIT = 45
_REVIEW_NOTE_LIMIT = 4000

# App Store metadata locales, used to catch typos before they reach the API.
# Apple adds to this occasionally, so an unknown code only warns.
_LOCALES = {
    "ar-SA": "Arabic",
    "ca": "Catalan",
    "cs": "Czech",
    "da": "Danish",
    "de-DE": "German",
    "el": "Greek",
    "en-AU": "English (Australia)",
    "en-CA": "English (Canada)",
    "en-GB": "English (U.K.)",
    "en-US": "English (U.S.)",
    "es-ES": "Spanish (Spain)",
    "es-MX": "Spanish (Mexico)",
    "fi": "Finnish",
    "fr-CA": "French (Canada)",
    "fr-FR": "French",
    "he": "Hebrew",
    "hi": "Hindi",
    "hr": "Croatian",
    "hu": "Hungarian",
    "id": "Indonesian",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "ms": "Malay",
    "nl-NL": "Dutch",
    "no": "Norwegian",
    "pl": "Polish",
    "pt-BR": "Portuguese (Brazil)",
    "pt-PT": "Portuguese (Portugal)",
    "ro": "Romanian",
    "ru": "Russian",
    "sk": "Slovak",
    "sv": "Swedish",
    "th": "Thai",
    "tr": "Turkish",
    "uk": "Ukrainian",
    "vi": "Vietnamese",
    "zh-Hans": "Chinese (Simplified)",
    "zh-Hant": "Chinese (Traditional)",
}
KNOWN_LOCALES = frozenset(_LOCALES)

_TEMPLATE_COMMENT = (
    f"name is at most {_NAME_LIMIT} characters, description at most "
    f"{_DESCRIPTION_LIMIT}. Run `y2 asc iap locales` for the locale codes."
)

_TEMPLATE_LOCALIZATIONS = {
    "en-US": {"name": "Remove ads", "description": "One-time purchase."},
    "zh-Hans": {"name": "移除广告", "description": "一次性付费。"},
}


def iap_list(*, bundle_id: str | None, key: str | None) -> None:
    bundle_id = bundle_id or _settings.load().get("asc", "bundleId")
    if not bundle_id:
        console.fatal("Missing bundle id. Pass --bundle-id or set asc.bundleId in y2.json.")
    token = bearer_token(api_key(key))
    app_id = find_app_id(token, bundle_id)
    purchases = get(token, f"/v1/apps/{app_id}/inAppPurchasesV2?limit=200")["data"]
    if not purchases:
        console.print(f"No in-app purchases found for [cyan]{bundle_id}[/cyan].")
        return
    for purchase in purchases:
        attributes = purchase["attributes"]
        console.print(
            f"[cyan]{attributes['productId']}[/cyan] "
            f"id={purchase['id']} "
            f"state={attributes.get('state')} "
            f"name={attributes.get('name')!r}"
        )


def iap_localizations(
    *,
    config: pathlib.Path | None,
    bundle_id: str | None,
    product_id: str | None,
    key: str | None,
) -> None:
    bundle_id, product_id, _ = _resolve_target(config, bundle_id, product_id)
    token = bearer_token(api_key(key))
    purchase = _find_purchase(token, bundle_id, product_id)
    current = _current_localizations(token, purchase["id"])
    console.print(
        f"[cyan]{product_id}[/cyan] id={purchase['id']} "
        f"state={purchase['attributes'].get('state')}"
    )
    if not current:
        console.print("No localizations yet.")
        return
    for locale in sorted(current):
        attributes = current[locale]["attributes"]
        console.print(
            f"  {locale:<8} {attributes['name']!r} {attributes.get('description')!r}"
        )


def iap_sync(
    *, config: pathlib.Path | None, yes: bool, key: str | None
) -> None:
    settings = _load(config)
    bundle_id, product_id, localizations = _target(settings, None, None)
    note_file = settings.get_path("asc", "iap", "reviewNote")
    screenshot = settings.get_path("asc", "iap", "reviewScreenshot")
    note = None
    if note_file is not None and note_file.is_file():
        note = normalized(note_file.read_text(encoding="utf-8"))
    _validate(localizations, note_file, note, screenshot)

    token = bearer_token(api_key(key))
    purchase = _find_purchase(token, bundle_id, product_id)
    current = _current_localizations(token, purchase["id"])

    old_note = normalized(purchase["attributes"].get("reviewNote") or "")
    new_note = note is not None and note != old_note
    old_screenshot = None
    new_screenshot = False
    if screenshot is not None:
        image = screenshot.read_bytes()
        old_screenshot = _current_screenshot(token, purchase["id"])
        new_screenshot = old_screenshot is None or old_screenshot["attributes"].get(
            "sourceFileChecksum"
        ) != _checksum(image)

    creates, updates = [], []
    for locale, copy in sorted(localizations.items()):
        existing = current.get(locale)
        if existing is None:
            creates.append(locale)
        elif (
            existing["attributes"]["name"] != copy["name"]
            or existing["attributes"].get("description") != copy["description"]
        ):
            updates.append(locale)

    untouched = sorted(set(current) - set(localizations))
    console.print(
        f"create [green]{len(creates)}[/green], "
        f"update [yellow]{len(updates)}[/yellow], "
        f"unchanged {len(localizations) - len(creates) - len(updates)}"
    )
    if untouched:
        console.print(
            "[dim]on App Store Connect but not in the config: "
            f"{', '.join(untouched)}[/dim]"
        )

    if not (creates or updates or new_note or new_screenshot):
        console.print("Nothing to do.")
        return

    console.print()
    for locale in creates:
        _print_change(locale, None, localizations[locale])
    for locale in updates:
        _print_change(locale, current[locale]["attributes"], localizations[locale])
    if new_note:
        console.print("[yellow]~ review note[/yellow]")
        print_lines("-", "red", old_note)
        print_lines("+", "green", note)
    if new_screenshot:
        console.print("[yellow]~ review screenshot[/yellow]")
        if old_screenshot:
            name = old_screenshot["attributes"].get("fileName") or ""
            console.print(f"[red]-     {_markup_safe(name)}[/red]")
        console.print(f"[green]+     {_markup_safe(screenshot.name)}[/green]")

    console.print()
    if not yes:
        console.print("Dry run. Re-run with [cyan]--yes[/cyan] to send these changes.")
        return

    for locale in creates:
        copy = localizations[locale]
        post(
            token,
            "/v1/inAppPurchaseLocalizations",
            {
                "data": {
                    "type": "inAppPurchaseLocalizations",
                    "attributes": {
                        "locale": locale,
                        "name": copy["name"],
                        "description": copy["description"],
                    },
                    "relationships": {
                        "inAppPurchaseV2": {
                            "data": {"type": "inAppPurchases", "id": purchase["id"]}
                        }
                    },
                }
            },
        )
        console.print(f"created [cyan]{locale}[/cyan]")

    for locale in updates:
        copy = localizations[locale]
        localization_id = current[locale]["id"]
        patch(
            token,
            f"/v1/inAppPurchaseLocalizations/{localization_id}",
            {
                "data": {
                    "type": "inAppPurchaseLocalizations",
                    "id": localization_id,
                    "attributes": {
                        "name": copy["name"],
                        "description": copy["description"],
                    },
                }
            },
        )
        console.print(f"updated [cyan]{locale}[/cyan]")

    if new_note:
        patch(
            token,
            f"/v2/inAppPurchases/{purchase['id']}",
            {
                "data": {
                    "type": "inAppPurchases",
                    "id": purchase["id"],
                    "attributes": {"reviewNote": note},
                }
            },
        )
        console.print("updated the review note")

    if new_screenshot:
        _replace_screenshot(
            token, purchase["id"], old_screenshot, screenshot.name, image
        )
        console.print("uploaded the review screenshot")

    console.print("\nRun [cyan]y2 asc iap submit[/cyan] to send it for review.")


def iap_submit(
    *,
    config: pathlib.Path | None,
    bundle_id: str | None,
    product_id: str | None,
    yes: bool,
    key: str | None,
) -> None:
    bundle_id, product_id, _ = _resolve_target(config, bundle_id, product_id)
    token = bearer_token(api_key(key))
    purchase = _find_purchase(token, bundle_id, product_id)
    console.print(
        f"[cyan]{product_id}[/cyan] id={purchase['id']} "
        f"state={purchase['attributes'].get('state')}"
    )
    if not yes:
        console.print(
            "Dry run. Re-run with [cyan]--yes[/cyan] to submit this in-app purchase "
            "for App Store review."
        )
        return
    post(
        token,
        "/v1/inAppPurchaseSubmissions",
        {
            "data": {
                "type": "inAppPurchaseSubmissions",
                "relationships": {
                    "inAppPurchaseV2": {
                        "data": {"type": "inAppPurchases", "id": purchase["id"]}
                    }
                },
            }
        },
    )
    console.print("Submitted for review.")


def iap_template(*, bundle_id: str, product_id: str, locales: str | None) -> None:
    if locales:
        wanted = [code.strip() for code in locales.replace(",", " ").split()]
        unknown = [code for code in wanted if code not in KNOWN_LOCALES]
        if unknown:
            console.fatal(
                f"Not App Store locale codes: {', '.join(unknown)}\n"
                "Run `y2 asc iap locales` for the list."
            )
        # Empty values on purpose: `sync` refuses to run until they are filled in.
        body = {code: {"name": "", "description": ""} for code in wanted}
    else:
        body = _TEMPLATE_LOCALIZATIONS

    # Straight to stdout, not the shared stderr console: this output is meant to
    # be redirected into a file or piped.
    print(
        json.dumps(
            {
                "asc": {
                    "bundleId": bundle_id,
                    "iap": {
                        "productId": product_id or f"{bundle_id}.premium",
                        "_comment": _TEMPLATE_COMMENT,
                        "localizations": body,
                    },
                },
            },
            indent=2,
            ensure_ascii=False,
        )
    )


def iap_locales() -> None:
    # Stdout too, so the list can be grepped.
    for code, language in _LOCALES.items():
        print(f"{code:<8} {language}")


_FIELDS = ("name", "description")


def _print_change(locale: str, before: dict | None, after: dict) -> None:
    """Report one localization the way `git diff` reports a hunk."""
    if before is None:
        console.print(f"[green]+ {locale}[/green]")
        for field in _FIELDS:
            console.print(f"[green]+     {field:<12} {_markup_safe(after[field])}[/green]")
        return

    console.print(f"[yellow]~ {locale}[/yellow]")
    for field in _FIELDS:
        old = before.get(field) or ""
        new = after[field]
        if old == new:
            console.print(f"[dim]      {field:<12} {_markup_safe(old)}[/dim]")
        else:
            console.print(f"[red]-     {field:<12} {_markup_safe(old)}[/red]")
            console.print(f"[green]+     {field:<12} {_markup_safe(new)}[/green]")


def _markup_safe(text: str) -> str:
    """Stop square brackets in the copy being read as console markup."""
    return text.replace("[", r"\[")


def _load(config: pathlib.Path | None) -> _settings.Settings:
    if config is None:
        return _settings.load()
    return _settings.Settings(_settings.parse(config), config)


def _resolve_target(
    config: pathlib.Path | None, bundle_id: str | None, product_id: str | None
) -> tuple[str, str, dict]:
    return _target(_load(config), bundle_id, product_id)


def _target(
    settings: _settings.Settings, bundle_id: str | None, product_id: str | None
) -> tuple[str, str, dict]:
    bundle_id = bundle_id or settings.get("asc", "bundleId")
    product_id = product_id or settings.get("asc", "iap", "productId")
    localizations = settings.get("asc", "iap", "localizations", default={})
    if not bundle_id:
        console.fatal("Missing bundle id. Pass --bundle-id or set asc.bundleId in y2.json.")
    if not product_id:
        console.fatal(
            "Missing product id. Pass --product-id or set asc.iap.productId in y2.json."
        )
    return bundle_id, product_id, localizations


def _validate(
    localizations: dict,
    note_file: pathlib.Path | None,
    note: str | None,
    screenshot: pathlib.Path | None,
) -> None:
    if not localizations and note_file is None and screenshot is None:
        console.fatal('There are no localizations to sync. Set asc.iap.localizations in y2.json.')
    problems = []
    if note_file is not None and note is None:
        problems.append(f"reviewNote not found: {note_file}")
    if note is not None and len(note) > _REVIEW_NOTE_LIMIT:
        problems.append(
            f"reviewNote is {len(note)} characters, limit is {_REVIEW_NOTE_LIMIT}"
        )
    if screenshot is not None and not screenshot.is_file():
        problems.append(f"reviewScreenshot not found: {screenshot}")
    for locale, copy in sorted(localizations.items()):
        if locale not in KNOWN_LOCALES:
            console.warning(f"{locale}: not a known App Store locale, sending anyway.")
        if not isinstance(copy, dict):
            problems.append(f"{locale}: entry must be an object")
            continue
        name = copy.get("name") or ""
        description = copy.get("description") or ""
        if not name:
            problems.append(f"{locale}: name is empty")
        if not description:
            problems.append(f"{locale}: description is empty")
        if len(name) > _NAME_LIMIT:
            problems.append(
                f"{locale}: name is {len(name)} characters, limit is {_NAME_LIMIT} ({name})"
            )
        if len(description) > _DESCRIPTION_LIMIT:
            problems.append(
                f"{locale}: description is {len(description)} characters, "
                f"limit is {_DESCRIPTION_LIMIT} ({description})"
            )
    if problems:
        console.fatal(
            f"{len(problems)} problem(s) found, nothing was sent:\n  "
            + "\n  ".join(problems)
        )


def _find_purchase(token: str, bundle_id: str, product_id: str) -> dict:
    app_id = find_app_id(token, bundle_id)
    purchases = get(token, f"/v1/apps/{app_id}/inAppPurchasesV2?limit=200")["data"]
    for purchase in purchases:
        if purchase["attributes"]["productId"] == product_id:
            return purchase
    known = ", ".join(p["attributes"]["productId"] for p in purchases) or "(none)"
    console.fatal(
        f"No in-app purchase with product id {product_id}.\nAvailable: {known}"
    )


def _current_localizations(token: str, purchase_id: str) -> dict:
    # The localizations hang off the v2 in-app purchase resource, not v1.
    page = get(
        token, f"/v2/inAppPurchases/{purchase_id}/inAppPurchaseLocalizations?limit=200"
    )
    return {entry["attributes"]["locale"]: entry for entry in page["data"]}


def _checksum(image: bytes) -> str:
    return hashlib.md5(image).hexdigest()


def _current_screenshot(token: str, purchase_id: str) -> dict | None:
    return get(
        token, f"/v2/inAppPurchases/{purchase_id}/appStoreReviewScreenshot"
    ).get("data")


def _replace_screenshot(
    token: str,
    purchase_id: str,
    old: dict | None,
    name: str,
    image: bytes,
) -> None:
    # A purchase holds one review screenshot, so the old one has to go first.
    if old is not None:
        delete(token, f"/v1/inAppPurchaseAppStoreReviewScreenshots/{old['id']}")
    reserved = post(
        token,
        "/v1/inAppPurchaseAppStoreReviewScreenshots",
        {
            "data": {
                "type": "inAppPurchaseAppStoreReviewScreenshots",
                "attributes": {"fileName": name, "fileSize": len(image)},
                "relationships": {
                    "inAppPurchaseV2": {
                        "data": {"type": "inAppPurchases", "id": purchase_id}
                    }
                },
            }
        },
    )["data"]
    upload(reserved["attributes"]["uploadOperations"], image)
    patch(
        token,
        f"/v1/inAppPurchaseAppStoreReviewScreenshots/{reserved['id']}",
        {
            "data": {
                "type": "inAppPurchaseAppStoreReviewScreenshots",
                "id": reserved["id"],
                "attributes": {
                    "uploaded": True,
                    "sourceFileChecksum": _checksum(image),
                },
            }
        },
    )
