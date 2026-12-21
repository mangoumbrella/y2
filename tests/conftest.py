import sys

import pytest

from y2 import _config


# Building an app and sending it to App Store Connect needs a Mac.
if sys.platform == "win32":
    collect_ignore = [
        "test_app_store.py",
        "test_app_store_assets.py",
        "test_feedback.py",
        "test_iap.py",
        "test_tempdir.py",
        "test_testflight.py",
    ]


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    """Keep every test away from the real temporary directories."""
    root = tmp_path / "y2"
    root.mkdir()
    monkeypatch.setattr(_config, "get_tempdir_root", lambda: root)
    return root
