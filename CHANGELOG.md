# Changelog

All notable changes to Thor Mirror. Versions follow [Semantic Versioning](https://semver.org/).

## [0.8.2] - 2026-12-01

### Fixed
- Thor view: the small buttons were wrong. On the AYN Thor the bottom-left button is **Home** and the bottom-right one is **Back**, Select / Start sit at the top corners of the bottom screen, and the AYN button in the middle sends `F24`. Home lit the AYN button, Back lit the wrong corner and the AYN button lit nothing; each one now lights up in its own place.

## [0.8.1] - 2026-12-01

### Added
- **Set up buttons** (Thor view): a button at the top of the window (or `T`) asks you to press Home, Back, the AYN button, Select and Start one by one, and remembers what each one sends — for a firmware that sends other codes. Saved in `settings.json`; `Space` skips a button, `Esc` cancels.
- Every console button the view does not know is now written to `thor_mirror.log` (not only gamepad buttons).

## [0.8.0] - 2026-12-01

### Added
- **Shared clipboard** (with control on): `Ctrl+V` in the window pastes the PC's text on the console; text copied on the console arrives in the PC's clipboard. Accents and emoji included.

### Fixed
- Thor view: pressing Y (left) lit X (top) and the other way round. The AYN Thor reports these two buttons crossed; they now light up in the right place.

## [0.7.0] - 2026-12-01

### Added
- **Thor view**: a third layout for both screens that draws the whole console, laid out like the AYN Thor — left stick above the D-pad, X/Y/A/B above the right stick, L1/R1 on the front edge with L2/R2 behind, the two small buttons at the bottom corners of the bottom screen and the main menu button at the bottom in the middle. Each button you press lights up with a ripple in its own colour, the sticks move inside their light rings, and the analog triggers fill up. Choose it in the menu, with the *Layout* button, or with `L`.
- The console's buttons are read with Android's built-in `getevent` through adb (USB or Wi-Fi): nothing more is installed on the console. Buttons the view does not know are written to `thor_mirror.log`.

## [0.6.2] - 2026-11-30

### Changed
- The Windows package is built with a PyInstaller launcher compiled from source and carries version information (product name, author, version), to reduce false antivirus alerts such as `Behavior:Win32/DefenseEvasion.A!ml`.

### Added
- A "Windows Defender blocks Thor Mirror" section in the README.

## [0.6.1] - 2026-11-30

### Changed
- Both screens are laid out like the AYN Thor: the bottom screen is centered right under the top one, slightly smaller, with a thin hinge gap and a dark body around them.
- The picture is always recorded at the screen's own size; the quality presets now change the bitrate only.
- Error messages on screen are shorter; the details go to `thor_mirror.log`.

### Fixed
- The picture was shrunk inside large black borders with the *Smooth* and *Balanced* presets.
- Sound capture failed with "No system context": the Android context is now prepared on the console program's main thread.
- The console build asks you to accept Google's Android SDK license yourself, instead of answering for you.

## [0.6.0] - 2026-11-30

### Added
- **Sound**: on the console, on the PC (the console is silent), or on both (Android 13+).
- **Control from the PC**: mouse touches the screen under it (main or bottom), right click = Back, middle click = Home, keyboard keys.
- `thor-mirror-server.jar`, a small program sent to the console at each connection for sound and control.
- `build-server.bat` and a **Build console part** button, with portable Java and Android tools.

## [0.4.0] - 2026-11-30

### Added
- A menu: screen, quality, Start. Buttons over the picture when the mouse moves.
- **Build the .exe** button when running from the source code.

## [0.3.0] - 2026-11-30

### Added
- Quality presets (`Q`, `1`–`4`), frame counter (`F`), help (`H`), saved settings.

### Changed
- Each screen is decoded in its own background thread; only new pictures are drawn.

### Fixed
- The window was bigger than the screen with Windows display scaling.

## [0.2.0] - 2026-11-30

### Added
- Both screens at once, stacked or side by side (`B`, `L`).

## [0.1.0] - 2026-11-30

### Added
- First version: picture over USB, automatic switch to Wi-Fi and back, bottom screen, full screen.
