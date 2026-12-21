import os
import subprocess
import time

import pytest

from y2 import _config, xcode_impl


def age(path, days):
    then = time.time() - days * 24 * 60 * 60
    os.utime(path, (then, then), follow_symlinks=False)


def names(root):
    return sorted(path.name for path in root.iterdir())


def test_only_old_leftovers_are_removed(root, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file").touch()
    for name, days in (("old", 4), ("recent", 2)):
        (root / name).mkdir()
        (root / name / "file").touch()
        age(root / name, days)
    (root / "link").symlink_to(outside)
    age(root / "link", 4)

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
