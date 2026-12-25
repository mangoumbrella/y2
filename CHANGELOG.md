# Changelog

## [Unreleased]

- New `y2 asc app-store metadata` sets the text of a listing, such as the description and keywords, from a directory with a folder per language. Only text that differs is sent.
- New `y2 asc app-store screenshots` sets the screenshots of a version from such a directory too. It tells the device of an image by its size, an Apple Watch included, and sends only the images that App Store Connect does not have yet.

## v2026.13

- `y2 asc testflight upload` removes its copy of the project and its build files when
  it fails or is interrupted, not only when it succeeds.
- It also removes temporary directories of earlier runs after three days, including
  archives and packages that were kept there.
- `y2 asc testflight --help` mentions `y2 asc app-store status`, which shows the state
  of the latest builds.
- `y2 asc build-and-upload`, which needed fastlane, is gone. Use
  `y2 asc testflight upload`.

## v2026.12

- New `y2 asc app-store create` creates a version on App Store Connect.
- New `y2 asc app-store assets` sets the product page header and search results images of a version, one for all languages or one for each.

## v2026.11

- New `y2 asc testflight feedback` shows the screenshots and crashes that testers sent, and saves them with their crash logs with `--output`.

## v2026.10

- `y2 asc iap sync` sends the review note and the review screenshot of an in-app
  purchase, from the files `asc.iap.reviewNote` and `asc.iap.reviewScreenshot`
  name.

## v2026.9

- `y2 asc testflight` and `y2 asc app-store` take `--platform visionos`.

## v2026.8

- New `y2 asc app-store` commands to release a version that is on TestFlight: `status`, `whats-new`, `attach` and `submit`. `whats-new` takes the text in several languages from a JSON file or standard input.

## v2026.7

- Updated all dependencies. On Python 3.11 and later, with cyclopts 5, usage errors such as an unknown option exit with code 2 instead of 1.

## v2026.6

- `y2 asc testflight` can set the changelog in several languages: `asc.testflight.changelog` can be an object keyed by locale, and `changelogCommand` can use `{locale}`.
- `y2 asc testflight` can put macOS apps on TestFlight, with `--platform macos`.
- `y2 asc testflight` stops before building if the app on App Store Connect does not have the platform.

## v2026.5

This release is not backwards compatible.

- The `y2 xcode` commands are now part of `y2 asc`: `y2 asc bump` and `y2 asc build-and-upload`.
- `y2 xcode testflight` is now `y2 asc testflight upload`, and its `--distribute` option is `y2 asc testflight distribute`, which no longer needs the settings for building.
- In `y2.json`, `bundleId` and everything in `xcode` moved into `asc`.
- App Store Connect keys are `.p8` files with names, defined once per machine in `~/.config/y2/config.json`. `asc.key` and `asc.signingKey`, `$Y2_ASC_KEY` and `$Y2_ASC_SIGNING_KEY`, or `--key` and `--signing-key` name the one to use.
- Removed `--key-path`, `asc.keyPath`, the previous `$Y2_ASC_*` environment variables, and in-app purchase files that are not a `y2.json`.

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
