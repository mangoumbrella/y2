# y2

Why have two when one will do?

`y2` is a command line tool that collects the small chores that come up while
shipping an app: talking to App Store Connect, bumping Xcode versions, tidying
up merged branches, and a few odds and ends.

## Install

`y2` is on [PyPI](https://pypi.org/project/y2) and needs Python 3.10 or newer.

Run it without installing anything:

```console
uvx y2 --help
```

Or install it as a tool:

```console
uv tool install y2
```

```console
pipx install y2
```

## A quick tour

Publish in-app purchase localizations from a file you keep in your repo:

```console
y2 asc iap template --locales en-US,ja > y2.json
y2 asc iap sync          # shows what would change
y2 asc iap sync --yes    # sends it
```

Bump the build number of an Xcode project, and commit it:

```console
y2 asc bump --commit
```

Build an iOS, macOS or visionOS app and put it on TestFlight, after a run that sends nothing:

```console
y2 asc testflight upload --dry-run
y2 asc testflight upload
y2 asc testflight upload --platform macos
y2 asc testflight upload --platform visionos
```

Get an App Store version ready and submit it for review. Without `--yes`, these
only show what they would do:

```console
y2 asc app-store status
y2 asc app-store create 2026.1 --yes
y2 asc app-store whats-new 2026.1 --file notes.json --yes
y2 asc app-store metadata 2026.1 --dir store/metadata --yes
y2 asc app-store screenshots 2026.1 --dir store/screenshots --yes
y2 asc app-store assets 2026.1 --header header.png --yes
y2 asc app-store attach 2026.1 12 --yes
y2 asc app-store submit 2026.1 --yes
```

`notes.json` holds What's New by language, such as
`{"en-US": "Bug fixes.", "zh-Hans": "修复问题。"}`. Use `--file -` to read it from
another command.

`metadata` and `screenshots` take a directory with a folder per language, such as
`store/metadata/en-US/description.txt` and `store/screenshots/en-US/01-home.png`.
What is already on App Store Connect is not sent again.

Delete the local branches whose pull request has already been merged:

```console
y2 gh cleanup --dry-run
```

Print the version of an installed package:

```console
y2 pv y2
```

## Configuration

Commands share one optional `y2.json`, found in the current directory or the
nearest parent inside the repository. Its sections follow the commands:

```json
{
  "asc": {
    "bundleId": "com.example.MyApp",
    "teamId": "ABCDE12345",
    "key": "release",
    "signingKey": "admin",
    "project": "MyApp.xcodeproj",
    "scheme": "MyApp",
    "iap": {
      "productId": "com.example.MyApp.premium",
      "localizations": {},
      "reviewNote": "review/remove-ads.txt",
      "reviewScreenshot": "review/remove-ads.png"
    },
    "testflight": {"groups": ["Beta Testers"], "changelog": "Version {version}."}
  },
  "gh": {"cleanup": {"baseBranch": "main"}},
  "hig": {"download": {"to": "hig", "numThreads": 8}}
}
```

Paths are relative to the file. Flags and environment variables win over it, and
flags that approve something, such as `--yes`, cannot be set in it.

What belongs to a machine rather than a repository goes in
`~/.config/y2/config.json`, with sections that follow the commands too. It holds
the App Store Connect keys that `asc.key` and `asc.signingKey` name:

```json
{
  "asc": {
    "keys": {
      "release": {
        "keyId": "ABC123DEFG",
        "issuerId": "00000000-0000-0000-0000-000000000000",
        "path": "~/.appstoreconnect/private_keys/AuthKey_ABC123DEFG.p8"
      },
      "admin": {
        "keyId": "HIJ456KLMN",
        "issuerId": "00000000-0000-0000-0000-000000000000",
        "path": "~/.appstoreconnect/private_keys/AuthKey_HIJ456KLMN.p8"
      }
    }
  }
}
```

One key can do both jobs. `signingKey` is optional, and without it Xcode signs
with the Apple ID it is signed in to.

## Reference

Every command, flag and environment variable is listed under
[Commands](commands.md), generated from `y2` itself.

## Source

`y2` lives at [github.com/mangoumbrella/y2](https://github.com/mangoumbrella/y2)
and is licensed under the Apache License 2.0.
