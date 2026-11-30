# Contributing to Thor Mirror

Thanks for helping! Bug reports, device reports and pull requests are welcome.

## Reporting a problem

Use the **Bug report** form in [Issues](../../issues/new/choose) and attach `thor_mirror.log` (next to `ThorMirror.exe`). Lines starting with `device:` come from the console program and are often the most useful.

Reports from devices other than the AYN Thor are very welcome: use the **Device report** form, even when everything works.

## Project layout

| Path | What it is |
|---|---|
| `thor_mirror.py` | The PC app: menu, picture, sound player, control, USB/Wi-Fi switching |
| `server/src/com/thormirror/` | The console program (Java): sound capture, input injection |
| `release/` | Files added next to `ThorMirror.exe` in the Windows package |
| `licenses/` | Licenses of code adapted from other projects |
| `docs/` | Logo and icons |
| `.github/workflows/build-windows.yml` | Builds the package and publishes Releases |

## Running from source (Windows)

Nothing is installed on Windows: the tools go into `tools/`, which is ignored by git.

1. `local-test.bat` — downloads a portable Python and adb, installs the packages from `requirements.txt`, and opens the app.
2. `build-server.bat` — builds `thor-mirror-server.jar`. The first time it downloads a portable JDK 17 and Google's Android command-line tools (about 500 MB) and asks you to accept Google's Android SDK license.
3. In the app's menu, **Build the .exe** — makes `package/ThorMirror/` with PyInstaller.

With Python already installed: `python -m pip install -r requirements.txt`, then `python thor_mirror.py`.

## Releasing

1. Update `VERSION` in `thor_mirror.py` and `server/.../Server.java`, and the [changelog](CHANGELOG.md).
2. Commit, then create a tag such as `v0.6.1` (or a Release with that tag on GitHub).
3. GitHub Actions builds the console program and the `.exe`, and attaches `ThorMirror-v0.6.1-windows.zip` to the Release.

## Code style

- Python: standard library first, comments that explain *why*, user-facing text in plain English.
- Java: Java 8 syntax (it is compiled with `-source 8`), no Android SDK classes beyond API 30 without a version check.
- Keep the app usable without the console program: sound and control are optional.

## Licensing

Thor Mirror is under the [MIT License](LICENSE). By contributing, you agree that your contributions are under the same license. Code adapted from another project must keep its license and notices (see `licenses/`).
