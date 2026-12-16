# Changelog

All notable changes to Thor Mirror. Versions follow [Semantic Versioning](https://semver.org/).

## [0.11.0] - 2026-12-16

### Added
- **File transfer** (`F12` or *Files* in the toolbar, while mirroring): a panel, like the *Apps* one, that can be moved by its title.
  - **Send files to the console**: the Windows file picker (several files at once); the files go into the folder shown in the panel, *Download* (`/sdcard/Download`) at first. The console's apps (gallery, file managers) see them right away.
  - **Browse the console**: *Download*, *Internal storage* and each *SD card*, folders first, sizes shown, *Up* (`Backspace`) and *Read again* (`F5`).
  - **Get files from the console**: click a file, or the arrow on the right of a file or a whole folder: it is copied to `Downloads\Thor Mirror` on the PC (*PC folder* opens it).
  - **Progress**: each transfer shows a bar, its % and its speed, and can be stopped; *Stop all* when several wait. Transfers go one after the other and keep going when the panel is closed: the *Files* button then shows the %. A short message says when a file arrived. A file is never overwritten (`name (2).ext`), and a stopped or failed transfer leaves no half file behind.
  - It uses adb's own transfer protocol (the one behind `adb push` / `adb pull`), spoken directly to the adb server: exact progress, works over USB and Wi-Fi, no extra program started per file. Drag and drop is still not used.

## [0.10.1] - 2026-12-11

### Fixed
- **Wi-Fi: the console is found again when its address changed**, or when the PC doesn't see adb's own network announcements. When the usual ways find nothing, Thor Mirror now looks for the console itself: its own mDNS question (the console's name holds its serial number), then the last known address (port 5555, then the Wireless debugging ports, only when you click *Start*), then every address of the PC's network on port 5555. The console is recognised by its serial number (`ro.serialno`, saved in `device_id.txt` at each connection), not by its MAC address (Android changes it). While it searches, the screen says *Looking for the console on the Wi-Fi...*; if nothing is found it now says to turn on *Wireless debugging*. Each step is written in `thor_mirror.log`.
- *Set up buttons* (Thor view) and *Gamepad keys* were saved under the same name in `settings.json`, so changing a gamepad key wiped the learned Thor buttons. The learned buttons now have their own place (`thor_buttons`); old settings are moved there by themselves.
- *Gamepad keys*: `F6`–`F11` and `Esc` are kept by Thor Mirror and can no longer be given to a button (they never reached the console); a short message asks for another key.

### Added
- **Console gamepad: Xbox mode / Standard mode** (toolbar *More* list): the AYN Thor's gamepad can be set to *Standard* in the console's settings; A / B and X / Y then lit up crossed in the Thor view. With *Standard mode* they light up right, and the keyboard-as-gamepad presses the right buttons too. The gamepad's name is now written in `thor_mirror.log`.

### Changed
- **Set up buttons** (`T`, Thor view) now also learns A, B, X, Y, L1, R1, L3 and R3, not only Home, Back, AYN, Select and Start: a console or firmware that sends other codes (or swaps A/B) lights the right buttons. `Backspace` during the setup brings back the default buttons.
- **Set up buttons is easier to find**: new key `F7`, which works even with *Control from the PC* on (`T` went to the console then, so nothing happened), and a *Set up buttons* entry in the toolbar's *More* list in Thor view.
- **Help when no console is found**: the menu now says *Allow USB debugging on the console* while the console waits for its "Allow USB debugging?" answer, and the *No console found* help tells how to turn on USB debugging. The READMEs have a step-by-step *Before you start* guide, linked from the top (developer options with the 7 taps on *Build number*, USB debugging, *File transfer* mode, the "Allow USB debugging?" window with *Always allow*, data cable, what to try when nothing is found), with the menu names in English and French.
- README: a *Gamepad keys* section explains how to give any key to any button.

## [0.10.0] - 2026-12-09

### Added
- **App launcher** (`F8` or *Apps* in the toolbar): the console's games and apps with their names and icons, *Games* or *All*, type to search, open one on the top or the bottom screen.
- **Keyboard as a gamepad** (`F6`, *Keyboard* in the toolbar or *More settings*): the chosen keys press the console's gamepad buttons and move its sticks and triggers, as if from the console's own gamepad. Every key can be changed (*Gamepad keys...*); keys are kept by their place on the keyboard, so the defaults (WASD left stick, arrows D-pad, I J K L for Y X A B, Q E 1 3 for L1 R1 L2 R2...) work on QWERTY and AZERTY. The keys go into the console's own gamepad, so emulators see them like its real buttons, and A, B, X, Y press the buttons with those letters on the AYN Thor (A on the right, B at the bottom).
- **Screenshots and videos**: `F9` saves a PNG of each shown screen at the console's own size; `F10` starts / stops an .mp4 video. The video is the console's own H.264 picture written as it comes (no new encoding: full quality, almost no CPU), each picture at the time it arrived. It goes on across the 3-minute restarts and USB <-> Wi-Fi switches. Files in `Videos\Thor Mirror` (*Captures* button in the menu). Camera and record buttons in the toolbar, a red `REC m:ss` in the corner indicator, a white flash on screenshots. **With the console's sound** (AAC), even when the sound stays on the console.
- **Update inside the app**: with the installed version, *Update* downloads the new setup, checks its size and SHA-256 (new `.sha256` file published with each Release), runs it silently and opens the new version; settings are kept. The zip version still opens the download page.
- **Code signing ready** in the GitHub build (off until a signing service is set up): SignPath or Azure Artifact Signing. See [docs/CODE_SIGNING.md](docs/CODE_SIGNING.md).

### Changed
- **Lighter menu**: a short status pill (`Connected by USB`, `AYN Thor on Wi-Fi`...) with the full text on hover; the explanations under each choice became help bubbles shown when the mouse rests on it; sound, control, console screen and refresh rate are folded under *More settings* (one-line summary when closed, remembered); the update notice is a small pill next to the status.
- **New icons**, drawn by the program (no image files): play, Wi-Fi, USB, screens, camera, record, folder, help, bug, settings... in the menu and the toolbar.
- *Show the screens* no longer prints the long screen ids (they go to `thor_mirror.log`).
- **Lighter toolbar** while mirroring: one row, with sound, control, console screen and refresh rate under a *More* list.
- **Smooth rounded corners and circles** everywhere (they looked pixelated).
- The app list is a side panel that can be dragged, with names on two lines and the full name on hover.

### Fixed
- Installer: "DeleteFile failed; code 5" on `adb.exe` when Thor Mirror's own adb was still running. The installer now stops it first.
- App icons: most apps showed only a letter. The console part now gives Android what it needs to draw modern (adaptive) icons.

## [0.9.0] - 2026-12-07

### Added
- **Console screen while mirroring** (menu, toolbar or `O`): *Stays on*, *Dark* or *Off*. *Dark* puts every screen's backlight at its lowest: the console's own buttons and touch keep working. *Off* turns both panels off for the most savings, but on the AYN Thor the console's own buttons and touch sleep with the panels: control it from the PC. The screens come back when mirroring ends, when the option changes or when Thor Mirror closes; if Thor Mirror is killed, at the next start. A firmware that lights a screen up by itself is overruled every 2 s.
- **Console refresh rate: 60 Hz or 120 Hz** (menu, toolbar or `R`, also while mirroring). 60 Hz by default: the AYN Thor's top screen runs up to 120 Hz, so the video encoder had up to twice the work and the console heated more. Its own setting comes back at the end, even after a crash (at the next connection).
- **English or French**, chosen at the top of the menu (English by default).
- **Colour code** used everywhere: green = USB / cool / good, blue = Wi-Fi, gold = busy or your choice, red = problem. Each quality, the refresh rate and the pictures per second have their colour, in the menu, the toolbar and the corner indicator.
- **Update notice**: the menu tells you when a newer version is out on GitHub, with a Download button.
- **Report a bug**: a button in the menu opens the GitHub issue page; after a crash, Thor Mirror offers to open it.
- **Connect without a cable** (Android 11+ wireless debugging): *Without a cable* in the menu shows the steps and big boxes for the 6-digit pairing code (no camera needed, made for the AYN Thor); a QR code is offered for devices with a camera. If the network search fails, type the IP address & port shown on the console. Thor Mirror finds the console on the network by itself (mDNS), pairs, connects, and finds it again next time. The code is asked only once (Android's security): afterwards, with *Wireless debugging* on, the menu shows "AYN Thor found on Wi-Fi" and Start connects with no cable and no code, even if the console's port changed after a restart.
- **Lists in the toolbar**: while mirroring, the screen, layout, quality, Hz, sound, control and console screen buttons open a list to choose directly, instead of going through every choice.
- **Installer** (`ThorMirror-Setup-vX.Y.Z.exe`): installs for the current user without administrator rights, with a desktop shortcut, a Start menu entry and an uninstaller. The zip stays available for a portable use.
- **Loading bar** at start with its steps: connecting, preparing the console, first picture.
- **Corner indicator**: USB / Wi-Fi, quality and pictures per second in a small pill, faint until the mouse moves (`F` or *Info* hides it). Short messages appear there instead of over the picture.
- **A simpler, livelier interface**: bigger text, shorter hints, the toolbar has short labels with colour dots and goes on two rows in a narrow window. In the menu, the choices are segmented rows with a gold pill that slides to your choice, the layout row opens and closes smoothly, the page slides in, fits small windows by scaling down, and pages fade from one to the other. Buttons glow on hover, press in, and ripple where you click; the toolbar slides in and out.
- **Screenshots** in README.md and README.fr.md (`docs/screenshots/`), with a made-up demo picture on the console.

### Changed
- Mode changes (screen, layout, full screen) are instant and animated: the pictures glide to their new place, a screen that appears fades in, with no black screen.
- The picture starts sooner: sound, control and screen off start in the background instead of before the picture, and the screens of the console are read once per connection.
- Sound or control changes no longer restart the picture.
- Less work on the console: the shared clipboard is checked once a second instead of twice.
- Fewer hidden processes on the PC: the USB check every 2 s asks the adb server directly instead of starting `adb.exe` each time, which antivirus behaviour checks can find suspicious. The package is built without UPX packing and comes with `SHA256SUMS.txt`.

### Fixed
- The bottom screen could be shown very small or out of shape after a mode change: the layout was computed from the displayed picture's size instead of the console's. The last picture is now resized at once on every change of mode, window or full screen.
- "Waiting for the picture..." could stay a long time while playing: the last picture now stays on screen during the 3-minute restart (the next recording starts just before the limit) and during USB / Wi-Fi switches, a capture that sends nothing is started again after 2.5 s, and a screen whose picture has not arrived yet no longer hides the other one.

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
