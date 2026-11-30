import pathlib

import cyclopts


app = cyclopts.App(
    name="xcode",
    help="Manage Xcode project.",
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

    y2 xcode bump                              VERSION_BUILD 1 to 2
    y2 xcode bump --store-version              VERSION_STORE 2026.1 to 2026.2
    y2 xcode bump --store-version \\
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
        The .xcodeproj directory. Defaults to xcode.project in y2.json, then to the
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


@app.command
def build_and_upload(project_dir: pathlib.Path | None = None):
    """Build and upload the project using fastlane."""
    from . import xcode_impl

    return xcode_impl.build_and_upload(project_dir=project_dir)


# Laid out by hand, see _BUMP_HELP.
_TESTFLIGHT_HELP = """\
Build an iOS app and put it on TestFlight, without fastlane.

Archives a temporary copy of the project, uploads it, waits for App Store
Connect to process it, sets the changelog, and adds it to beta groups. Adding a
build to an external group can notify its testers. Settings come from the
y2.json in your repo:

    {
      "bundleId": "com.example.MyApp",
      "xcode": {
        "workspace": "MyApp.xcworkspace",
        "scheme": "MyApp",
        "teamId": "ABCDE12345",
        "signingKey": {
          "keyId": "ABC123DEFG",
          "issuerId": "00000000-0000-0000-0000-000000000000",
          "path": "~/.appstoreconnect/private_keys/AuthKey_ABC123DEFG.p8"
        },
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
    signingKey        optional, signs without an Apple ID in Xcode
    groups            optional beta groups, internal or external
    changelog         used when there is no changelogCommand, or it prints nothing
    changelogCommand  optional, run in the directory of y2.json
    changelogLocale   optional, defaults to en-US
    crashlytics       optional, uploads the symbols to Firebase Crashlytics

The build number is uploaded as it is in the project, and the project is bumped
once the upload succeeds. Pass --no-bump to leave it alone. To finish a build that was uploaded but not distributed:

    y2 xcode testflight --distribute 2026.1 12

Uploaded archives move to ~/Library/Developer/Xcode/Archives, where the Organizer
lists them, and the temporary files are removed. A failed build keeps its files,
and a dry run its ipa, until `y2 clean`.

It needs an App Store Connect API key, see `y2 asc --help`.

Signing uses the Apple ID in Xcode, or the signingKey when there is one. That is an
App Store Connect API key with the Admin role, which cloud signing requires. It can be
another key than the one that uploads, so that the Admin key signs and does nothing
else. Keep it on this Mac only, as it reaches the whole account.\
"""


@app.command(help=_TESTFLIGHT_HELP, help_format="plaintext")
def testflight(
    *,
    dry_run: bool = False,
    bump: bool = True,
    distribute: tuple[str, str] | None = None,
    key_path: pathlib.Path | None = None,
):
    """Build an iOS app and put it on TestFlight.

    Parameters
    ----------
    dry_run
        Build, export and check everything, but send nothing.
    bump
        Raise VERSION_BUILD in the project once the build is uploaded, uncommitted.
    distribute
        Only distribute a build that is already uploaded, given as its version
        and build number.
    key_path
        App Store Connect API key JSON. Defaults to $Y2_ASC_KEY_PATH.
    """
    from . import testflight_impl

    return testflight_impl.testflight(
        dry_run=dry_run,
        bump=bump,
        distribute_existing=distribute,
        key_path=key_path,
    )
