import os
import time
import types

from y2 import _config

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

    made = _config.mkdtemp(prefix="testflight.")

    assert names(root) == sorted(["link", "recent", made.name])
    assert (outside / "file").exists()
