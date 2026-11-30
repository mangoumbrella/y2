# Changelog

## [Unreleased]

Nothing noticeable unreleased.

## v2026.4

- `y2 xcode testflight` can sign with an App Store Connect API key, set as `xcode.signingKey` in `y2.json`, so it works without an Apple ID in Xcode.

## v2026.3

- All commands now share one optional `y2.json` for their settings.
- `y2 asc iap template` now prints a `y2.json`. Files in the previous format still work when passed to the other `iap` commands.
- New `y2 xcode testflight` command to build an iOS app and put it on TestFlight, without fastlane.
- Add detailed instructions on how to set up xcode project for the version management feature.
- New documentation site at [y2.readthedocs.io](https://y2.readthedocs.io), with a command reference generated from the CLI itself.

## v2026.2

- New `y2 asc iap` commands to manage in-app purchase localizations on App Store Connect: `list`, `localizations`, `sync`, `submit`, `template` and `locales`.
- `y2` now depends on `pyjwt` to authenticate with the App Store Connect API.

## v2026.1

- New `y2 gh cleanup` command to cleanup unneeded branches.
- Improved startup time for commands other than `y2 hig`.
- Added a `--commit` flag to the `y2 xcode bump` command.

## v2025.4

- Added a new `y2 pv [PACKAGE]` command to print the installed PyPI package version.
- `y2` now supports running under Python 3.10-3.12.
- `y2` now depends on `yib`.

## v2025.3: Three in one

This release added three new commands:

- `y2 xcode build-and-upload`
- `y2 xcode bump`
- `y2 clean`

## v2025.2: A toast to Apple's Human Interface Guidelines

This release added the `y2 hig [download|extract]` commands, used for fetching data to feed the [Daily HIG bot](https://mastodon.social/@daily_hig).

## v2025.1

Initial release.
