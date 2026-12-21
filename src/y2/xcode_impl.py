from datetime import datetime
import pathlib
import re
import subprocess

from y2 import _settings
from y2._config import console


_PBXPROJ = "project.pbxproj"


def bump(
    xcode_project: pathlib.Path | None = None,
    store_version: bool = False,
    store_version_bump_year: bool = False,
    commit: bool = False,
):
    xcode_project = xcode_project or _settings.load().get_path("asc", "project")
    if xcode_project:
        pbxproj = xcode_project / _PBXPROJ
    else:
        for f in pathlib.Path.cwd().iterdir():
            if f.suffix == ".xcodeproj":
                pbxproj = f / _PBXPROJ
                break
        else:
            console.fatal("Cannot find an Xcode project in the current directory.")
    if not pbxproj.exists():
        console.fatal(f"Xcode project not found: {pbxproj!s}")

    if commit:
        _ensure_git_clean(pbxproj.parent.parent)

    content = pbxproj.read_text()
    builds = re.findall(r"\n\s+VERSION_BUILD = (\d+);\s*\n", content)
    stores = re.findall(r"\n\s+VERSION_STORE = (\d+)\.(\d+);\s*\n", content)
    if len(builds) != 2:
        console.fatal(f"No build version: {builds}")
    if len(set(builds)) != 1:
        console.fatal(f"Inconsistent build version: {builds}")
    if len(stores) != 2:
        console.fatal(f"No store version: {stores}")
    if len(set(stores)) != 1:
        console.fatal(f"Inconsistent store version: {stores}")
    next_build = int(builds[0]) + 1
    content = re.sub(
        r"(\n\s+VERSION_BUILD = )(\d+)(;\s*\n)", rf"\g<1>{next_build}\g<3>", content
    )
    if store_version:
        if store_version_bump_year:
            next_store_year = int(stores[0][0]) + 1
            current_year = datetime.now().year
            if next_store_year < current_year:
                next_store_year = current_year
            next_store = f"{next_store_year}.1"
        else:
            next_store_minor = int(stores[0][1]) + 1
            next_store = f"{stores[0][0]}.{next_store_minor}"
        content = re.sub(
            r"(\n\s+VERSION_STORE = )(\d+\.\d+)(;\s*\n)",
            rf"\g<1>{next_store}\g<3>",
            content,
        )
    pbxproj.write_text(content)

    if commit:
        _commit_changes(pbxproj.parent.parent, store_version=store_version)


def build_version(xcode_project: pathlib.Path) -> str | None:
    content = (xcode_project / _PBXPROJ).read_text(encoding="utf-8")
    match = re.search(r"\n\s+VERSION_BUILD = (\d+);", content)
    return match[1] if match else None


def _ensure_git_clean(directory: pathlib.Path) -> None:
    result = subprocess.run(
        ["git", "status", "--porcelain"], capture_output=True, text=True, cwd=directory
    )
    if result.returncode != 0:
        console.fatal("Failed to check git status")

    if result.stdout.strip():
        console.fatal(
            "Git status is not clean. Please commit or stash changes first. Changed files:\n\n"
            + result.stdout
        )


def _commit_changes(directory: pathlib.Path, store_version: bool) -> None:
    subprocess.check_call(["git", "add", "."], cwd=directory)
    if store_version:
        message = "Bump version after store release and uploading to TF."
    else:
        message = "Bump version after uploading to TF."
    subprocess.check_call(["git", "commit", "-m", message], cwd=directory)
