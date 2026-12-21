import sys

import pytest

from y2 import _config


skip_on_windows = pytest.mark.skipif(
    sys.platform == "win32",
    reason="Building an app and sending it to App Store Connect needs a Mac.",
)


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    """Keep every test away from the real temporary directories."""
    root = tmp_path / "y2"
    root.mkdir()
    monkeypatch.setattr(_config, "get_tempdir_root", lambda: root)
    return root
