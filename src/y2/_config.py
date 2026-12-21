import pathlib
import tempfile

from yib.yconsole import Console


console = Console(stderr=True)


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
    return pathlib.Path(tempfile.mkdtemp(prefix=prefix, dir=root))
