"""The App Store Connect API client shared by the commands that talk to it."""

import hashlib
import json
import os
import pathlib
import time
from typing import Callable, NamedTuple, TypeVar
import urllib.error
import urllib.request

from y2 import _settings
from y2._config import console


_HOST = "https://api.appstoreconnect.apple.com"

_T = TypeVar("_T")


class Key(NamedTuple):
    key_id: str
    issuer_id: str
    path: pathlib.Path


def bearer_token(key: Key) -> str:
    import jwt

    now = int(time.time())
    return jwt.encode(
        {
            "iss": key.issuer_id,
            "iat": now,
            "exp": now + 900,
            "aud": "appstoreconnect-v1",
        },
        key.path.read_text(encoding="utf-8"),
        algorithm="ES256",
        headers={"kid": key.key_id, "typ": "JWT"},
    )


def api_key(name: str | None) -> Key:
    """The key that talks to App Store Connect."""
    name = _key_name(name, "Y2_ASC_KEY", "key")
    if not name:
        console.fatal(
            "No App Store Connect API key. Pass --key or set $Y2_ASC_KEY or asc.key "
            f"in y2.json to the name of a key in {_settings.user_path()}. "
            "See `y2 asc --help`."
        )
    return _named_key(name)


def signing_key(name: str | None) -> Key | None:
    """The key that signs, or None to sign with the Apple ID in Xcode."""
    # Never the key that uploads, which may lack the role that signing needs.
    name = _key_name(name, "Y2_ASC_SIGNING_KEY", "signingKey")
    return _named_key(name) if name else None


def _key_name(flag: str | None, variable: str, setting: str) -> str | None:
    return flag or os.environ.get(variable) or _settings.load().get("asc", setting)


def _named_key(name: str) -> Key:
    settings = _settings.load_user()
    keys = settings.get("asc", "keys", default={})
    if name not in keys:
        console.fatal(
            f"No key named {name} in asc.keys of {_settings.user_path()}.\n"
            f"Available: {', '.join(sorted(keys)) or '(none)'}"
        )
    for field in ("keyId", "issuerId", "path"):
        if not isinstance(settings.require("asc", "keys", name, field), str):
            console.fatal(
                f"asc.keys.{name}.{field} must be a string in {settings.path}."
            )
    # Absolute, as xcodebuild runs in other directories and accepts nothing else.
    path = settings.get_path("asc", "keys", name, "path").resolve()
    if not path.is_file():
        console.fatal(f"App Store Connect key not found: {path}")
    return Key(keys[name]["keyId"], keys[name]["issuerId"], path)


def connect(settings: _settings.Settings, key: str | None) -> tuple[str, str]:
    """A token, and the id of the app that y2.json names."""
    bundle_id = settings.require("asc", "bundleId")
    token = bearer_token(api_key(key))
    return token, find_app_id(token, bundle_id)


def find_app_id(token: str, bundle_id: str) -> str:
    apps = get(token, f"/v1/apps?filter[bundleId]={bundle_id}&limit=200")["data"]
    if not apps:
        console.fatal(f"No app found with bundle id {bundle_id}.")
    return apps[0]["id"]


def get(token: str, path: str) -> dict:
    return _request("GET", token, path, None)


def get_with_related(token: str, path: str) -> list[tuple[dict, dict[str, list]]]:
    """Each entry, with the attributes of what the path includes by relationship."""
    page = get(token, path)
    included = {
        (entry["type"], entry["id"]): entry["attributes"]
        for entry in page.get("included", [])
    }
    result = []
    for entry in page["data"]:
        related = {}
        for name, relationship in entry["relationships"].items():
            data = relationship.get("data") or []
            links = data if isinstance(data, list) else [data]
            keys = [(link["type"], link["id"]) for link in links]
            related[name] = [included[key] for key in keys if key in included]
        result.append((entry, related))
    return result


def post(token: str, path: str, body: dict) -> dict:
    return _request("POST", token, path, body)


def patch(token: str, path: str, body: dict) -> dict:
    return _request("PATCH", token, path, body)


def delete(token: str, path: str) -> dict:
    return _request("DELETE", token, path, None)


def create_file(
    token: str,
    resource: str,
    name: str,
    data: bytes,
    *,
    relationships: dict,
    attributes: dict | None = None,
    committed: dict | None = None,
) -> str:
    """Create a resource that holds a file, and return its id."""
    reserved = post(
        token,
        f"/v1/{resource}",
        {
            "data": {
                "type": resource,
                "attributes": {
                    "fileName": name,
                    "fileSize": len(data),
                    **(attributes or {}),
                },
                "relationships": relationships,
            }
        },
    )["data"]
    upload(reserved["attributes"]["uploadOperations"], data)
    patch(
        token,
        f"/v1/{resource}/{reserved['id']}",
        {
            "data": {
                "type": resource,
                "id": reserved["id"],
                "attributes": {"uploaded": True, **(committed or {})},
            }
        },
    )
    return reserved["id"]


def checksum(data: bytes) -> str:
    """What App Store Connect compares a file it received against."""
    return hashlib.md5(data).hexdigest()


def poll(
    key: Key,
    check: Callable[[str], _T | None],
    *,
    seconds: float,
    interval: float,
    expired: str,
) -> _T:
    """Call check with a token until it returns something.

    It has to use send, so that an error which may pass does not end the wait.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            # Tokens last 15 minutes and processing can take longer.
            result = check(bearer_token(key))
            if result is not None:
                return result
        except ApiError as error:
            if not error.transient:
                console.fatal(str(error))
            console.warning(f"{error}, trying again")
        if time.monotonic() >= deadline:
            console.fatal(expired)
        time.sleep(interval)


def upload(operations: list[dict], data: bytes) -> None:
    """Send a file in the parts App Store Connect asked for when it was reserved."""
    for operation in operations:
        start = operation["offset"]
        request = urllib.request.Request(
            operation["url"],
            data=data[start : start + operation["length"]],
            method=operation["method"],
            headers={h["name"]: h["value"] for h in operation["requestHeaders"]},
        )
        try:
            _open(request, "Upload", timeout=300)
        except ApiError as error:
            console.fatal(str(error))


def download(url: str) -> bytes:
    """Get a file from a link that App Store Connect gave out, which needs no token."""
    return _open(urllib.request.Request(url), "Download", timeout=300)


class ApiError(Exception):
    def __init__(self, message: str, transient: bool):
        super().__init__(message)
        # Whether the same request may succeed if it is sent again.
        self.transient = transient


def _request(method: str, token: str, path: str, body: dict | None) -> dict:
    try:
        return send(method, token, path, body)
    except ApiError as error:
        console.fatal(str(error))


def send(method: str, token: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(
        _HOST + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    raw = _open(request, f"{method} {path}", timeout=60)
    return json.loads(raw) if raw else {}


def _open(request: urllib.request.Request, label: str, timeout: int) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise ApiError(
            f"{label} returned {error.code}\n  " + _error_detail(error.read()),
            transient=error.code == 429 or error.code >= 500,
        ) from error
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        reason = getattr(error, "reason", error)
        raise ApiError(f"{label} failed: {reason}", transient=True) from error


def _error_detail(payload: bytes) -> str:
    try:
        errors = json.loads(payload).get("errors", [])
    except (json.JSONDecodeError, AttributeError):
        return payload.decode("utf-8", "replace")
    return "\n  ".join(
        f"{error.get('title')}: {error.get('detail')}" for error in errors
    )
