import pathlib

import cyclopts


app = cyclopts.App(
    name="hig",
    help="Download and extract information from Apple's Human Interface Guidelines for the Daily HIG bot.",
)


@app.command()
def download(
    to: pathlib.Path | None = None,
    num_threads: int | None = None,
    website_loading_wait_seconds: float | None = None,
):
    """Download Apple's HIG to a directory."""
    from . import _settings, hig_impl

    settings = _settings.load()
    if to is None:
        to = settings.get_path("hig", "download", "to")
    if num_threads is None:
        num_threads = settings.get("hig", "download", "numThreads", default=8)
    if website_loading_wait_seconds is None:
        website_loading_wait_seconds = settings.get(
            "hig", "download", "websiteLoadingWaitSeconds", default=5.0
        )
    return hig_impl.download(
        to=to,
        num_threads=num_threads,
        website_loading_wait_seconds=website_loading_wait_seconds,
    )


@app.command()
def extract(hig_directory: pathlib.Path):
    """Extract information from downloaded Apple's HIG."""
    from . import hig_impl

    return hig_impl.extract(hig_directory=hig_directory)
