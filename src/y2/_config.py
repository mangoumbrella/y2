import contextlib
import pathlib
import shutil
import tempfile
import time

from yib.yconsole import Console


console = Console(stderr=True)

# Far longer than any run takes, so a run in progress is never removed.
_LEFTOVER_SECONDS = 3 * 24 * 60 * 60


def normalized(text: str) -> str:
    """Text as App Store Connect hands it back, for telling whether it changed."""
    return text.replace("\r\n", "\n").strip()


def print_lines(sign: str, color: str, text: str) -> None:
    for line in text.splitlines():
        console.print(f"{sign}     {line}", style=color, markup=False)


def stop_for_problems(problems: list[str]) -> None:
    if problems:
        console.fatal(
            f"{len(problems)} problem(s) found, nothing was sent:\n  "
            + "\n  ".join(problems)
        )


def get_tempdir_root() -> pathlib.Path:
    return pathlib.Path(tempfile.gettempdir()) / "y2"


def mkdtemp(prefix: str | None = None) -> pathlib.Path:
    root = get_tempdir_root()
    root.mkdir(exist_ok=True)
    _remove_leftovers(root)
    return pathlib.Path(tempfile.mkdtemp(prefix=prefix, dir=root))


def _remove_leftovers(root: pathlib.Path) -> None:
    """Remove what earlier runs left behind, a killed one cannot clean up itself."""
    oldest = time.time() - _LEFTOVER_SECONDS
    for path in root.iterdir():
        # Another run may remove it first.
        with contextlib.suppress(FileNotFoundError):
            if path.lstat().st_mtime < oldest:
                # Leaves files and symlinks alone.
                shutil.rmtree(path, ignore_errors=True)
