import os
import subprocess
import time
import types

import pytest

from y2 import _config, xcode_impl

from conftest import skip_on_windows

pytestmark = skip_on_windows(
    "Only building an app uses the temporary directories, which needs a Mac."
)


def names(root):
    return sorted(path.name for path in root.iterdir())


def test_only_old_leftovers_are_removed(root, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file").touch()
    for name in ("old", "recent"):
        (root / name).mkdir()
        (root / name / "file").touch()
    (root / "link").symlink_to(outside)
    # The clock moves instead of the link, as Windows cannot change a link's time.
    day = 24 * 60 * 60
    now = time.time() + 4 * day
    os.utime(root / "recent", (now - 2 * day, now - 2 * day))
    monkeypatch.setattr(_config, "time", types.SimpleNamespace(time=lambda: now))

    made = _config.mkdtemp(prefix="build.")

    assert names(root) == sorted(["link", "recent", made.name])
    assert (outside / "file").exists()


@pytest.mark.parametrize("fails", [False, True])
def test_build_and_upload_removes_its_copy(root, tmp_path, monkeypatch, fails):
    project = tmp_path / "App"
    (project / ".git").mkdir(parents=True)
    (project / "fastlane").mkdir()
    (project / "fastlane" / "Gymfile").touch()
    built = []

    def check_call(args, **kwargs):
        if args[0] == "cp":
            return subprocess.run(args, check=True)
        built.append((kwargs["cwd"] / "fastlane" / "Gymfile").exists())
        if fails:
            raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(xcode_impl.subprocess, "check_call", check_call)
    if fails:
        with pytest.raises(subprocess.CalledProcessError):
            xcode_impl.build_and_upload(project)
    else:
        xcode_impl.build_and_upload(project)
    assert built == [True]
    assert names(root) == []
    assert (project / "fastlane" / "Gymfile").exists()
