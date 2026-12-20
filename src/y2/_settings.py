"""Settings from y2.json, the one config file every command shares.

A second file, ~/.config/y2/config.json, holds what belongs to a machine rather than to
a repository. Sections of both follow the top-level commands. Flags that approve something, such as --yes, are
deliberately absent: a file must not be able to send anything by itself.
"""

import json
import os
import pathlib
from typing import Any

from y2._config import console


NAME = "y2.json"

_STRINGS = "a list of strings"
_OBJECT = "an object"
_NUMBER = "a number"
_INTEGER = "an integer"
_STRING = "a string"
_LOCALIZED = "a string, or an object of strings keyed by locale"

_CHECKS = {
    _STRING: lambda value: isinstance(value, str),
    _STRINGS: lambda value: (
        isinstance(value, list) and all(isinstance(item, str) for item in value)
    ),
    _OBJECT: lambda value: isinstance(value, dict),
    _LOCALIZED: lambda value: (
        isinstance(value, str)
        or isinstance(value, dict)
        and all(isinstance(v, str) for k, v in value.items() if k != "_comment")
    ),
    _INTEGER: lambda value: isinstance(value, int) and not isinstance(value, bool),
    _NUMBER: lambda value: (
        isinstance(value, (int, float)) and not isinstance(value, bool)
    ),
}

_SCHEMA = {
    "asc": {
        "bundleId": _STRING,
        "teamId": _STRING,
        "key": _STRING,
        "signingKey": _STRING,
        "project": _STRING,
        "workspace": _STRING,
        "scheme": _STRING,
        "iap": {
            "productId": _STRING,
            "localizations": _OBJECT,
            "reviewNote": _STRING,
            "reviewScreenshot": _STRING,
        },
        "testflight": {
            "groups": _STRINGS,
            "changelog": _LOCALIZED,
            "changelogCommand": _STRINGS,
            "changelogLocale": _STRING,
            "crashlytics": {"uploadSymbols": _STRING, "googleServiceInfo": _STRING},
        },
    },
    "gh": {"cleanup": {"baseBranch": _STRING}},
    "hig": {
        "download": {
            "to": _STRING,
            "numThreads": _INTEGER,
            "websiteLoadingWaitSeconds": _NUMBER,
        }
    },
}

# The user picks the names in asc.keys, so _asc_api checks what they hold.
_USER_SCHEMA = {"asc": {"keys": _OBJECT}}


class Settings:
    def __init__(self, data: dict, path: pathlib.Path | None):
        self._data = data
        self.path = path

    @property
    def directory(self) -> pathlib.Path:
        """Where y2.json is, or the current directory without one."""
        return self.path.parent if self.path else pathlib.Path.cwd()

    def get(self, *keys: str, default: Any = None) -> Any:
        value: Any = self._data
        for key in keys:
            if not isinstance(value, dict) or key not in value:
                return default
            value = value[key]
        return value

    def get_path(self, *keys: str) -> pathlib.Path | None:
        """A path setting, relative to y2.json rather than the current directory."""
        value = self.get(*keys)
        return self.directory / pathlib.Path(value).expanduser() if value else None

    def require(self, *keys: str) -> Any:
        value = self.get(*keys)
        if not value:
            console.fatal(f"Set {'.'.join(keys)} in {self.path or NAME}.")
        return value


def load() -> Settings:
    path = _find(pathlib.Path.cwd())
    if path is None:
        return Settings({}, None)
    return Settings(parse(path), path)


def user_path() -> pathlib.Path:
    root = os.environ.get("XDG_CONFIG_HOME")
    base = pathlib.Path(root) if root else pathlib.Path.home() / ".config"
    return base / "y2" / "config.json"


def load_user() -> Settings:
    """The settings of this machine."""
    path = user_path()
    if not path.exists():
        return Settings({}, None)
    return Settings(parse(path, _USER_SCHEMA), path)


def parse(path: pathlib.Path, schema: dict = _SCHEMA) -> dict:
    data = read_json(path)
    problems = _problems(data, schema, "")
    if problems:
        console.fatal(f"Problems in {path}:\n  " + "\n  ".join(problems))
    return data


def read_json(path: pathlib.Path) -> dict:
    if not path.exists():
        console.fatal(f"Config file not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        console.fatal(f"{path} is not valid JSON: {error}")
    if not isinstance(data, dict):
        console.fatal(f"{path} must hold a JSON object.")
    return data


def _find(start: pathlib.Path) -> pathlib.Path | None:
    """The nearest y2.json, looking no further up than the repository."""
    for directory in (start, *start.parents):
        if (directory / NAME).is_file():
            return directory / NAME
        if (directory / ".git").exists():
            return None
    return None


def _problems(data: dict, schema: dict, prefix: str) -> list[str]:
    problems = []
    for key, value in data.items():
        name = prefix + key
        if key == "_comment":
            continue
        if key not in schema:
            problems.append(f"{name} is not a known setting")
        elif isinstance(schema[key], dict):
            if isinstance(value, dict):
                problems += _problems(value, schema[key], f"{name}.")
            else:
                problems.append(f"{name} must be {_OBJECT}")
        elif not _CHECKS[schema[key]](value):
            problems.append(f"{name} must be {schema[key]}")
    return problems
