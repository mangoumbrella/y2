import pathlib
from typing import Annotated, Literal

import cyclopts


# The keys of testflight_impl.PLATFORMS, which is imported too late to name them.
_Platform = Literal["ios", "macos", "visionos"]


# These help texts are laid out by hand, so their apps opt out of the default
# reStructuredText rendering, which reflows them into paragraphs.
_CREDENTIALS_HELP = """\
Talking to App Store Connect needs an API key, named by the first of:

    --key NAME

    $Y2_ASC_KEY

    asc.key in y2.json

Keys have names in ~/.config/y2/config.json, or in $XDG_CONFIG_HOME/y2 when
that is set. The file stays on this machine, while y2.json can be committed:

    {
      "asc": {
        "keys": {
          "release": {
            "keyId": "ABC123DEFG",
            "issuerId": "00000000-0000-0000-0000-000000000000",
            "path": "~/.appstoreconnect/private_keys/AuthKey_ABC123DEFG.p8"
          }
        }
      }
    }

Create the key under Users and Access > Integrations in App Store Connect.\
"""

_IAP_HELP = (
    """\
Manage in-app purchases.

Localizations and what App Review needs are read from the y2.json in your repo:

    {
      "asc": {
        "bundleId": "com.example.MyApp",
        "iap": {
          "productId": "com.example.MyApp.premium",
          "reviewNote": "review/remove-ads.txt",
          "reviewScreenshot": "review/remove-ads.png",
          "localizations": {
            "en-US":   {"name": "Remove ads", "description": "One-time purchase."},
            "zh-Hans": {"name": "移除广告", "description": "一次性付费。"}
          }
        }
      }
    }

The commands also take a path to another file like this one.

What each field means:

    bundleId       the app, as it appears in App Store Connect
    productId      the in-app purchase; `iap list` prints the ones you have
    localizations  keyed by locale code; `iap locales` prints every valid one
    name           at most 30 characters, surfaced as Product.displayName
    description    at most 45 characters, required by App Store Connect even
                   if your app never displays it
    reviewNote     optional, a text file of at most 4000 characters that only
                   App Review reads
    reviewScreenshot
                   optional, an image of the purchase in the app; a purchase
                   stays at Missing Metadata without one

Both paths are relative to the file that names them.

Both limits and every locale code are checked before anything is sent, so
mistakes surface locally. A locale that exists on App Store Connect but is
missing from your file is reported and left alone, so copy you would rather
edit by hand is never touched. The same goes for a review note or screenshot
the file does not name. A screenshot is sent again only when the file changed.

Start a file, fill it in, preview, then send:

    y2 asc iap list --bundle-id com.example.App
    y2 asc iap template --locales en-US,ja > y2.json
    y2 asc iap localizations
    y2 asc iap sync
    y2 asc iap sync --yes
    y2 asc iap submit --yes

`sync` and `submit` only report what they would do until you pass --yes.

"""
    + _CREDENTIALS_HELP
)

app = cyclopts.App(
    name="asc",
    help=f"Ship apps through App Store Connect.\n\n{_CREDENTIALS_HELP}",
    help_format="plaintext",
)

# Laid out by hand, so opt out of the default reStructuredText rendering, which
# reflows it into paragraphs.
_BUMP_HELP = """\
Bump app versions.

Versions live in two user-defined build settings that the app target's Debug and
Release configurations both carry, with the same values in each:

    CURRENT_PROJECT_VERSION = "$(VERSION_BUILD)";
    MARKETING_VERSION = "$(VERSION_STORE)";
    VERSION_BUILD = 1;
    VERSION_STORE = 2026.1;

To add them in Xcode, select the app target, then under Build Settings use the +
button ("Add User-Defined Setting") for VERSION_BUILD and VERSION_STORE, and
point the two built-in settings at them.

Set them on the app target only. A target-level setting is invisible to other
targets, so test targets keep their own literal versions, and each name has to
appear exactly twice in project.pbxproj for bump to run.

VERSION_BUILD is the build number, bumped on every upload. VERSION_STORE is the
version the App Store shows, written as <year>.<release> and bumped only when
you ship:

    y2 asc bump                              VERSION_BUILD 1 to 2
    y2 asc bump --store-version              VERSION_STORE 2026.1 to 2026.2
    y2 asc bump --store-version \\
                --store-version-bump-year    VERSION_STORE 2026.2 to 2027.1\
"""


@app.command(help=_BUMP_HELP, help_format="plaintext")
def bump(
    xcode_project: pathlib.Path | None = None,
    store_version: bool = False,
    store_version_bump_year: bool = False,
    commit: bool = False,
):
    """Bump app versions.

    Parameters
    ----------
    xcode_project
        The .xcodeproj directory. Defaults to asc.project in y2.json, then to the
        one in the current directory.
    store_version
        Also bump VERSION_STORE, for a release that reaches the App Store.
    store_version_bump_year
        With --store-version, bump the year instead of the release number.
        Never lands on a year earlier than the current one.
    commit
        Commit the bump. Requires a clean working tree.
    """
    from . import xcode_impl

    return xcode_impl.bump(
        xcode_project=xcode_project,
        store_version=store_version,
        store_version_bump_year=store_version_bump_year,
        commit=commit,
    )


# Laid out by hand, see _BUMP_HELP.
_TESTFLIGHT_HELP = """\
Put an iOS, macOS or visionOS app on TestFlight, without fastlane.

`upload` archives a temporary copy of the project, uploads it, waits for App
Store Connect to process it, sets the changelog, and adds it to beta groups.
Adding a build to an external group can notify its testers. Settings come from
the y2.json in your repo:

    {
      "asc": {
        "bundleId": "com.example.MyApp",
        "teamId": "ABCDE12345",
        "key": "release",
        "signingKey": "admin",
        "workspace": "MyApp.xcworkspace",
        "scheme": "MyApp",
        "testflight": {
          "groups": ["Beta Testers"],
          "changelog": "Version {version}.",
          "changelogCommand": ["./notes.sh", "{version}"],
          "crashlytics": {
            "uploadSymbols": "~/bin/upload-symbols",
            "googleServiceInfo": "MyApp/GoogleService-Info.plist"
          }
        }
      }
    }

What each setting means:

    workspace         or project; the workspace is built when both are set
    signingKey        optional name of a key, signs without an Apple ID in Xcode
    groups            optional beta groups, internal or external
    changelog         used without a changelogCommand, or when it prints nothing
    changelogCommand  optional, run in the directory of y2.json
    changelogLocale   optional, defaults to en-US
    crashlytics       optional, uploads the symbols to Firebase Crashlytics

For a changelog in several languages, key it by locale instead of setting a
changelogLocale. `y2 asc iap locales` prints the codes:

    "changelog": {
      "en-US":   "Version {version}.",
      "zh-Hans": "版本 {version}。"
    },
    "changelogCommand": ["./notes.sh", "{version}", "{locale}"]

The changelogCommand is still optional, and runs once for each of the locales.
Only those are set, so a language left out keeps what App Store Connect has.

The build number is uploaded as it is in the project, and the project is bumped
once the upload succeeds. Pass --no-bump to leave it alone. To finish a build
that was uploaded but not distributed, which needs none of the settings for
building:

    y2 asc testflight distribute 2026.1 12

Builds are for iOS unless --platform says otherwise. To give both apps the same
build number, bump only after the last one:

    y2 asc testflight upload --no-bump
    y2 asc testflight upload --platform macos

To see whether the latest builds are through beta review and being tested:

    y2 asc app-store status

To save the screenshots and crashes that testers sent:

    y2 asc testflight feedback --output feedback

Uploaded archives move to ~/Library/Developer/Xcode/Archives, where the
Organizer lists them, and the temporary files are removed. A failed build keeps
its files, and a dry run its ipa or pkg, until `y2 clean`.

It needs an App Store Connect API key, see `y2 asc --help`.

Signing uses the Apple ID in Xcode, unless a key is named by the first of:

    --signing-key NAME

    $Y2_ASC_SIGNING_KEY

    asc.signingKey in y2.json

The name is of a key in ~/.config/y2/config.json, see `y2 asc --help`. Cloud
signing requires the Admin role. It can be another key than the one that
uploads, so that y2 uses the Admin key to sign and for nothing else. Keep it on
this Mac only, as it reaches the whole account.\
"""


testflight = cyclopts.App(
    name="testflight",
    help=_TESTFLIGHT_HELP,
    help_format="plaintext",
)
app.command(testflight)


@testflight.command(name="upload")
def testflight_upload(
    *,
    platform: _Platform = "ios",
    dry_run: bool = False,
    bump: bool = True,
    key: str | None = None,
    signing_key: str | None = None,
):
    """Build an app, upload it and distribute it.

    Parameters
    ----------
    platform
        The platform to build for.
    dry_run
        Build, export and check everything, but send nothing.
    bump
        Raise VERSION_BUILD in the project once the build is uploaded, uncommitted.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    signing_key
        Name of the key to sign with. Defaults to $Y2_ASC_SIGNING_KEY, then to
        asc.signingKey in y2.json, then to the Apple ID in Xcode.
    """
    from . import testflight_impl

    return testflight_impl.upload(
        platform=platform,
        dry_run=dry_run,
        bump=bump,
        key=key,
        signing_key=signing_key,
    )


@testflight.command(name="distribute")
def testflight_distribute(
    version: str,
    build: str,
    *,
    platform: _Platform = "ios",
    dry_run: bool = False,
    key: str | None = None,
):
    """Distribute a build that is already uploaded.

    Parameters
    ----------
    version
        Version of the build, e.g. 2026.1.
    build
        Build number.
    platform
        The platform of the build.
    dry_run
        Check everything, but send nothing.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import testflight_impl

    return testflight_impl.distribute_uploaded(
        version, build, platform=platform, dry_run=dry_run, key=key
    )


@testflight.command(name="feedback")
def testflight_feedback(
    *,
    output: pathlib.Path | None = None,
    limit: int = 20,
    key: str | None = None,
):
    """Show the screenshots and crashes that testers sent, newest first.

    Parameters
    ----------
    output
        Also save each one in a folder of its own in this directory, with its crash
        log or screenshots. The tester's email address is left out.
    limit
        How many to show at most, up to 200.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import feedback_impl

    return feedback_impl.feedback(output=output, limit=limit, key=key)


# Laid out by hand, see _BUMP_HELP.
_APP_STORE_HELP = """\
Get an App Store version ready and submit it for review.

With a build on TestFlight, a release goes:

    y2 asc app-store status
    y2 asc app-store create 2026.1 --yes
    y2 asc app-store whats-new 2026.1 --file notes.json --yes
    y2 asc app-store metadata 2026.1 --dir store/metadata --yes
    y2 asc app-store screenshots 2026.1 --dir store/screenshots --yes
    y2 asc app-store assets 2026.1 --header header.png --yes
    y2 asc app-store attach 2026.1 12 --yes
    y2 asc app-store submit 2026.1 --yes

Without --yes, all but the first only report what they would do.

`create` takes over how the last version was released and its copyright.

`whats-new` takes the text from a JSON file, keyed by locale:

    {
      "en-US":   "Bug fixes.",
      "zh-Hans": "修复问题。"
    }

`y2 asc iap locales` prints the codes. --file - reads standard input, for text
that another command prints:

    ./notes.sh 2026.1 | y2 asc app-store whats-new 2026.1 --file -

The text is at most 4000 characters, and everything is checked before anything
is sent. A language that is on App Store Connect but not in the file is
reported and left alone. One that is only in the file is an error, as a new
language also needs a description and keywords.

`metadata` and `screenshots` take a directory with a folder per language:

    store/metadata/en-US/description.txt
    store/screenshots/en-US/01-home.png

The text files are name, subtitle, privacy_url, description, keywords,
promotional_text, release_notes, marketing_url and support_url, each with .txt.
A file that is missing or has no text leaves that text alone.

Screenshots are PNG or JPEG. Their size in pixels tells which device they are
for, and they are shown in the order of their file names. Those of a device
replace what App Store Connect has for that device, where an image that is
already there is not sent again. A device or a language with no files here is
left alone.

Versions are for iOS unless --platform says otherwise.

It needs an App Store Connect API key, see `y2 asc --help`.\
"""


app_store = cyclopts.App(
    name="app-store",
    help=_APP_STORE_HELP,
    help_format="plaintext",
)
app.command(app_store)


@app_store.command(name="status")
def app_store_status(*, platform: _Platform = "ios", key: str | None = None):
    """Show the latest App Store versions and TestFlight builds.

    Parameters
    ----------
    platform
        The platform to show.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_impl

    return app_store_impl.status(platform=platform, key=key)


@app_store.command(name="create")
def app_store_create(
    version: str,
    *,
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Create a version on App Store Connect.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    platform
        The platform of the version.
    yes
        Actually create the version instead of only reporting it.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_impl

    return app_store_impl.create(version, platform=platform, yes=yes, key=key)


@app_store.command(name="whats-new")
def app_store_whats_new(
    version: str,
    *,
    file: Annotated[pathlib.Path, cyclopts.Parameter(allow_leading_hyphen=True)],
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Set What's New of a version, in several languages.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    file
        JSON file with the text keyed by locale, or - for standard input.
    platform
        The platform of the version.
    yes
        Actually send the changes instead of only reporting them.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_impl

    return app_store_impl.whats_new(
        version, file=file, platform=platform, yes=yes, key=key
    )


@app_store.command(name="metadata")
def app_store_metadata(
    version: str,
    *,
    directory: Annotated[pathlib.Path, cyclopts.Parameter(name="--dir")],
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Set the text of the listing of a version, from a folder per language.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    directory
        Directory with a folder per language, such as en-US/description.txt.
    platform
        The platform of the version.
    yes
        Actually send the changes instead of only reporting them.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_metadata_impl

    return app_store_metadata_impl.metadata(
        version, directory=directory, platform=platform, yes=yes, key=key
    )


@app_store.command(name="screenshots")
def app_store_screenshots(
    version: str,
    *,
    directory: Annotated[pathlib.Path, cyclopts.Parameter(name="--dir")],
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Set the screenshots of a version, from a folder per language.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    directory
        Directory with a folder of images per language, such as en-US/01.png.
    platform
        The platform of the version.
    yes
        Actually send the screenshots instead of only reporting them.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_screenshots_impl

    return app_store_screenshots_impl.screenshots(
        version, directory=directory, platform=platform, yes=yes, key=key
    )


@app_store.command(name="assets")
def app_store_assets(
    version: str,
    *,
    header: str | None = None,
    search_results: str | None = None,
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Set the product page header and search results images of a version.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    header
        Image for the top of the product page. {locale} in the path stands for each
        language of the version.
    search_results
        Image for search results, with the same use of {locale}.
    platform
        The platform of the version.
    yes
        Actually send the images instead of only reporting them.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_assets_impl

    return app_store_assets_impl.assets(
        version,
        header=header,
        search_results=search_results,
        platform=platform,
        yes=yes,
        key=key,
    )


@app_store.command(name="attach")
def app_store_attach(
    version: str,
    build: str,
    *,
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Choose the build of a version.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    build
        Build number, already uploaded and processed.
    platform
        The platform of the version.
    yes
        Actually attach the build instead of only reporting it.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_impl

    return app_store_impl.attach(
        version, build, platform=platform, yes=yes, key=key
    )


@app_store.command(name="submit")
def app_store_submit(
    version: str,
    *,
    platform: _Platform = "ios",
    yes: bool = False,
    key: str | None = None,
):
    """Submit a version for App Store review.

    Parameters
    ----------
    version
        The App Store version, e.g. 2026.1.
    platform
        The platform of the version.
    yes
        Actually submit instead of only reporting what would be submitted.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import app_store_impl

    return app_store_impl.submit(version, platform=platform, yes=yes, key=key)


iap = cyclopts.App(
    name="iap",
    help=_IAP_HELP,
    help_format="plaintext",
)
app.command(iap)


@iap.command(name="list")
def iap_list(*, bundle_id: str | None = None, key: str | None = None):
    """List the in-app purchases of an app.

    Parameters
    ----------
    bundle_id
        Bundle identifier of the app. Defaults to asc.bundleId in y2.json.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import iap_impl

    return iap_impl.iap_list(bundle_id=bundle_id, key=key)


@iap.command(name="localizations")
def iap_localizations(
    config: pathlib.Path | None = None,
    *,
    bundle_id: str | None = None,
    product_id: str | None = None,
    key: str | None = None,
):
    """Show the App Store Connect localizations of an in-app purchase.

    Parameters
    ----------
    config
        Config file to use instead of y2.json.
    bundle_id
        Bundle identifier of the app. Overrides the config file.
    product_id
        Product identifier of the in-app purchase. Overrides the config file.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import iap_impl

    return iap_impl.iap_localizations(
        config=config, bundle_id=bundle_id, product_id=product_id, key=key
    )


@iap.command(name="sync")
def iap_sync(
    config: pathlib.Path | None = None,
    *,
    yes: bool = False,
    key: str | None = None,
):
    """Create and update in-app purchase localizations from a config file.

    Shows what would change and stops there unless --yes is given.

    Parameters
    ----------
    config
        Config file to use instead of y2.json. See `y2 asc iap template`.
    yes
        Actually send the changes instead of only reporting them.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import iap_impl

    return iap_impl.iap_sync(config=config, yes=yes, key=key)


@iap.command(name="submit")
def iap_submit(
    config: pathlib.Path | None = None,
    *,
    bundle_id: str | None = None,
    product_id: str | None = None,
    yes: bool = False,
    key: str | None = None,
):
    """Submit an in-app purchase for App Store review.

    Parameters
    ----------
    config
        Config file to use instead of y2.json.
    bundle_id
        Bundle identifier of the app. Overrides the config file.
    product_id
        Product identifier of the in-app purchase. Overrides the config file.
    yes
        Actually submit instead of only reporting what would be submitted.
    key
        Name of the App Store Connect API key. Defaults to $Y2_ASC_KEY, then to
        asc.key in y2.json.
    """
    from . import iap_impl

    return iap_impl.iap_submit(
        config=config,
        bundle_id=bundle_id,
        product_id=product_id,
        yes=yes,
        key=key,
    )


@iap.command(name="template")
def iap_template(
    *,
    bundle_id: str = "com.example.MyApp",
    product_id: str = "",
    locales: str | None = None,
):
    """Print a starter y2.json with in-app purchase localizations.

    Without --locales you get a filled-in two-locale example to copy from. With
    --locales you get those locales with empty name and description fields;
    `sync` refuses to run until you fill them in.

    Parameters
    ----------
    bundle_id
        Bundle identifier to put in the generated config.
    product_id
        Product identifier to put in the generated config. Defaults to
        "<bundle-id>.premium".
    locales
        Comma or space separated locale codes to scaffold, e.g. "en-US,ja,de-DE".
        Run `y2 asc iap locales` for the accepted codes.
    """
    from . import iap_impl

    return iap_impl.iap_template(
        bundle_id=bundle_id, product_id=product_id, locales=locales
    )


@iap.command(name="locales")
def iap_locales():
    """List the locale codes App Store Connect accepts, with their languages.

    These are the valid keys of "localizations" in a config file. App Store
    Connect rejects anything else, and a code outside this list gets a warning
    before it is sent.
    """
    from . import iap_impl

    return iap_impl.iap_locales()
