"""The App Store Connect API client shared by the commands that talk to it."""

import json
import os
import pathlib
import time
import urllib.error
import urllib.request

from y2 import _settings
from y2._config import console


_HOST = "https://api.appstoreconnect.apple.com"


def bearer_token(key_path: pathlib.Path | None) -> str:
    import jwt

    key_id, issuer_id, private_key = load_credentials(key_path)
    now = int(time.time())
    return jwt.encode(
        {
            "iss": issuer_id,
            "iat": now,
            "exp": now + 900,
            "aud": "appstoreconnect-v1",
        },
        private_key,
        algorithm="ES256",
        headers={"kid": key_id, "typ": "JWT"},
    )


def load_credentials(key_path: pathlib.Path | None) -> tuple[str, str, str]:
    """Resolve an API key from a fastlane-style JSON file or the environment."""
    path = key_path or (
        pathlib.Path(os.environ["Y2_ASC_KEY_PATH"])
        if os.environ.get("Y2_ASC_KEY_PATH")
        else None
    )
    key_id = os.environ.get("Y2_ASC_KEY_ID")
    issuer_id = os.environ.get("Y2_ASC_ISSUER_ID")
    private_key = os.environ.get("Y2_ASC_PRIVATE_KEY")
    private_key_path = os.environ.get("Y2_ASC_PRIVATE_KEY_PATH")
    has_key_in_env = key_id and issuer_id and (private_key or private_key_path)
    if path is None and not has_key_in_env:
        path = _settings.load().get_path("asc", "keyPath")

    if path is not None:
        if not path.exists():
            console.fatal(f"App Store Connect key not found: {path}")
        try:
            key = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            console.fatal(f"App Store Connect key is not valid JSON: {error}")
        missing = [f for f in ("key_id", "issuer_id", "key") if not key.get(f)]
        if missing:
            console.fatal(f"Key file {path} is missing: {', '.join(missing)}")
        return key["key_id"], key["issuer_id"], key["key"]

    if private_key_path and not private_key:
        private_key = pathlib.Path(private_key_path).read_text(encoding="utf-8")
    if key_id and issuer_id and private_key:
        return key_id, issuer_id, private_key

    console.fatal(
        "No App Store Connect API key. Pass --key-path, set asc.keyPath in "
        "y2.json, or set $Y2_ASC_KEY_PATH to a JSON "
        'file with "key_id", "issuer_id" and "key", or set $Y2_ASC_KEY_ID, $Y2_ASC_ISSUER_ID '
        "and $Y2_ASC_PRIVATE_KEY_PATH."
    )


def find_app_id(token: str, bundle_id: str) -> str:
    apps = get(token, f"/v1/apps?filter[bundleId]={bundle_id}&limit=200")["data"]
    if not apps:
        console.fatal(f"No app found with bundle id {bundle_id}.")
    return apps[0]["id"]


def get(token: str, path: str) -> dict:
    return _request("GET", token, path, None)


def post(token: str, path: str, body: dict) -> dict:
    return _request("POST", token, path, body)


def patch(token: str, path: str, body: dict) -> dict:
    return _request("PATCH", token, path, body)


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
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        raise ApiError(
            f"{method} {path} returned {error.code}\n  " + _error_detail(error.read()),
            transient=error.code == 429 or error.code >= 500,
        ) from error
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        reason = getattr(error, "reason", error)
        raise ApiError(f"{method} {path} failed: {reason}", transient=True) from error
    return json.loads(raw) if raw else {}


def _error_detail(payload: bytes) -> str:
    try:
        errors = json.loads(payload).get("errors", [])
    except (json.JSONDecodeError, AttributeError):
        return payload.decode("utf-8", "replace")
    return "\n  ".join(
        f"{error.get('title')}: {error.get('detail')}" for error in errors
    )
