<div align="center">

<img src="docs/logo.png" alt="Thor Mirror logo" width="128">

# Thor Mirror

**See and control your Android handheld from your PC — over USB or Wi-Fi, with sound.<br>Made for the AYN Thor, both screens included.**

![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
![Device: Android 11+](https://img.shields.io/badge/device-Android%2011%2B-3DDC84)
![Made for the AYN Thor](https://img.shields.io/badge/made%20for-AYN%20Thor-ECB034)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

[Download](#download) · [Features](#features) · [How to use](#how-to-use) · [Troubleshooting](#troubleshooting) · [Français](README.fr.md)

</div>

---

Plug the cable in: the picture comes over **USB**, for the best quality. Unplug it: a few seconds later it is back over **Wi-Fi**, by itself. Plug it back in: back to USB.

Thor Mirror is a small Windows app with its own menu. It shows the main screen, the bottom screen, or **both at once, laid out like the AYN Thor**. It can play the console's sound on the PC and lets you use the PC's mouse and keyboard on the console. Nothing is installed on the console.

> [!NOTE]
> **Mainly tested on the AYN Thor** (Snapdragon 8 Gen 2, Android 13). Other Android devices should work but are not tested yet: [tell us how it goes](../../issues/new/choose).

> [!IMPORTANT]
> **First time?** Turn on **USB debugging** on the console first, or Thor Mirror finds nothing: [step-by-step guide](#before-you-start-turn-on-usb-debugging-once).

<p align="center">
  <img src="docs/screenshots/en/home.png" width="32%" alt="The menu">
  <img src="docs/screenshots/en/thor-view.png" width="32%" alt="Mirroring both screens in Thor view">
  <img src="docs/screenshots/en/wireless.png" width="32%" alt="Connect without a cable with the 6-digit code">
</p>
<p align="center"><sub>The menu · Both screens in Thor view (made-up demo picture) · Connect without a cable</sub></p>

## Features

| | |
|---|---|
| 🔌 **USB first, Wi-Fi when unplugged** | Switches by itself in a few seconds, both ways. Wi-Fi is set up for you while the cable is in. |
| 🖥️ **Main, bottom or both screens** | Both screens drawn like the device: the bottom screen centered under the top one. Or side by side. |
| 🎮 **Thor view** | The whole console on your PC: its buttons light up and its sticks move as you play. Great for videos and streams. |
| 🔊 **Sound where you want it** | On the console, on the PC (the console goes silent), or on both. |
| 🖱️ **Control from the PC** | Mouse = touch on the screen under it, right click = Back, middle click = Home, keyboard = keys. |
| 📋 **Shared clipboard** | `Ctrl+V` pastes the PC's text on the console; what you copy on the console lands in the PC's clipboard. |
| 🎚️ **Quality presets** | *Smooth*, *Balanced*, *Quality*, *Max* — switch any time. A small corner indicator shows USB / Wi-Fi, the quality and the pictures per second. |
| 🌙 **Console screen dark or off** | Optional: *Dark* (lowest backlight, the console's buttons still work) or *Off* (panels off, control it from the PC). Back to normal at the end. |
| 🧊 **60 Hz or 120 Hz** | The console runs at 60 Hz while mirroring (default), so it heats much less, or at 120 Hz for the smoothest picture. Change it any time; its own setting comes back at the end. |
| 📸 **Screenshots and videos** | `F9` saves a screenshot at the console's own size, `F10` starts / stops a video (.mp4 with the console's sound, full picture quality, almost no extra work). In `Videos\Thor Mirror`. |
| 🎮 **Apps and keyboard gamepad** | `F8` lists the console's games and apps (with icons) and opens one on the top or bottom screen. `F6` turns the keyboard into a gamepad (WASD stick, arrows D-pad...), every key can be changed. |
| 📁 **File transfer** | `F12` (or *Files* in the toolbar): send files from the PC to the console (Windows file picker, into *Download* or any folder you open), browse the console's folders (internal storage, SD card) and copy files or whole folders to the PC, with a progress bar. |
| ⬆️ **Updates inside the app** | When a new version is out, *Update* downloads it, checks it and installs it, then Thor Mirror opens again. Your settings stay. |
| 🌍 **English or French** | Pick the language at the top of the menu. |
| 🎨 **Colour code** | Green = USB / cool / good, blue = Wi-Fi, gold = busy or your choice, red = problem. |
| 🪟 **Simple app** | A short menu (the rarer settings fold under *More settings*, help appears when the mouse rests on a choice), then buttons over the picture when you move the mouse. Fits screens with Windows scaling. Remembers your choices. |

<p align="center">
  <img src="docs/thor-view.png" width="420" alt="Thor view: the whole console, with the pressed buttons lit up">
  <br><em>Thor view (illustration with simulated presses)</em>
</p>

## Before you start: turn on USB debugging (once)

> [!IMPORTANT]
> Thor Mirror talks to the console through Android's **USB debugging**. It is **off** on a new console, and Android hides it: without it, Thor Mirror shows **No console found**. Do these steps once, it takes 2 minutes. Menu names are given in English and, in brackets, in French.

**Step 1: become a developer**
1. On the console, open **Settings** (*Paramètres*).
2. Scroll all the way down and tap **About device** (*À propos de l'appareil*). On some devices it is called *About phone* or *About tablet*.
3. Find **Build number** (*Numéro de build*). It is often at the bottom of the page, sometimes inside *Software information*.
4. Tap **Build number 7 times** in a row. After a few taps the console counts down ("You are now 3 steps away from being a developer").
5. Type the console's PIN or pattern if it asks.
6. The message **"You are now a developer!"** (*Vous êtes maintenant développeur !*) shows up. If it says "No need, you are already a developer", that's fine too.

**Step 2: turn on USB debugging**
1. Go back to **Settings** › **System** (*Système*) › **Developer options** (*Options pour les développeurs*). Can't find it? Type `developer` in the search bar at the top of Settings.
2. Check that the switch at the top, **Use developer options** (*Utiliser les options pour les développeurs*), is **on**.
3. Scroll down to the *Debugging* (*Débogage*) part and turn on **USB debugging** (*Débogage USB*).
4. Tap **OK** on the warning.

**Step 3: plug the console in**
1. Plug the console into the PC with a USB **data** cable. Many cables only charge: if nothing happens at step 4, try another cable.
2. Plug it into the PC directly (not through a hub or a front port that is loose).
3. If the console shows a **"Use USB for"** (*Utiliser la connexion USB pour*) notification or window, choose **File transfer** (*Transfert de fichiers*). With *Charging only* some consoles hide the next window.

**Step 4: allow the PC**
1. Open Thor Mirror on the PC.
2. On the console's screen, the window **"Allow USB debugging?"** (*Autoriser le débogage USB ?*) appears. Thor Mirror's menu says *Allow USB debugging on the console* while it waits.
3. Tick **Always allow from this computer** (*Toujours autoriser sur cet ordinateur*), then tap **Allow** (*Autoriser*).
4. Thor Mirror's menu now shows **Connected by USB**: you are ready, click **Start**.

For Wi-Fi without a cable afterwards, see *No cable?* below (it uses *Wireless debugging* (*Débogage sans fil*), in the same *Developer options*).

**Still "No console found"?**
- No "Allow USB debugging?" window? Unplug and plug the cable again, and check that the console is unlocked (screen on).
- In *Developer options*, tap **Revoke USB debugging authorizations** (*Révoquer les autorisations de débogage USB*), then unplug and plug again: the window comes back.
- Turn *USB debugging* off and on again.
- Try another cable or USB port (a data cable, not a charge-only one).
- Close other tools that use adb (Android Studio, scrcpy, other mirroring apps) and restart Thor Mirror.
- Still stuck? Click **Report a bug** in the menu and attach `thor_mirror.log`.

## Download

1. Go to [**Releases**](../../releases) and download **`ThorMirror-Setup-v….exe`**.
2. Run it: Thor Mirror is installed for your user (no administrator rights), with a **desktop shortcut** and a Start menu entry. Everything needed is inside: no Python, no adb to install. To update, run the new installer; your settings are kept.

**No cable?** On Android 11+, click **Without a cable** in the menu, turn on *Wireless debugging* on the console (same Wi-Fi as the PC), tap *Pair device with pairing code* and type the 6-digit code in Thor Mirror (no camera needed; a QR code is there too for devices that have one). The code is needed only once (Android's security). Afterwards, as long as *Wireless debugging* is on, Thor Mirror finds the console on the Wi-Fi by itself ("AYN Thor found on Wi-Fi") and connects with no cable and no code, even if its port changed. If the console's address changed too (new address from the router), Thor Mirror searches the network for it and recognises it by its serial number.

Prefer no installation? Take **`ThorMirror-…-windows.zip`** instead and unzip it anywhere.

Thor Mirror tells you in its menu when a new version is out on GitHub.

> [!TIP]
> **"Windows protected your PC"?** Thor Mirror is not code-signed (a certificate is paid). Click **More info** › **Run anyway**. All the source code is in this repository.

## How to use

### First time

1. On the console, turn on **USB debugging** (see [Before you start](#before-you-start-turn-on-usb-debugging-once)).
2. Plug the console into the PC with a **USB data cable**.
3. Double-click **`ThorMirror.exe`** and accept the prompt on the console.
4. In the menu, choose the **screen**, **quality**, **sound** and **control**, then click **Start**.

### While mirroring

- **Move the mouse** to show the buttons: Menu, Screen, Quality, Layout, Sound, Control, Console screen off, Full screen, Info.
- Mode changes glide into place, and the last picture stays on screen while the capture restarts (every 3 minutes) or switches between USB and Wi-Fi.
- **Console screen** (menu or toolbar, `O`): *Dark* puts the backlight at its lowest and the console's buttons and touch keep working. *Off* turns the panels off: on the AYN Thor its own buttons and touch then sleep too, so control it from the PC. The picture still comes to the PC either way, and the screens come back when you go back to the menu, close Thor Mirror or change the option. If Thor Mirror is killed, they come back at the next start, or press the console's power button twice.
- **Console refresh rate** (menu, toolbar or `R`): *60 Hz* (default, less heat) or *120 Hz* (smoothest).
- Something wrong? **Report a bug** in the menu opens the GitHub issue page; attach `thor_mirror.log`.
- **Unplug the cable** whenever you like: the picture comes back over Wi-Fi (the PC and the console must be on the same network).
- **`Esc`** goes back to the menu.

### Keys

| Key | Action |
|---|---|
| `F9` | Screenshot (in `Videos\Thor Mirror`) |
| `F10` | Start / stop a video recording (with sound) |
| `F8` | Apps of the console: open a game |
| `F12` | Files: send files to the console, get files from it |
| `F6` | Keyboard as a gamepad, on / off |
| `F11` / double click | Full screen |
| `Esc` | Leave full screen, back to the menu, or quit |
| `B` | Main screen › bottom screen › both screens |
| `L` | Both screens: stacked › side by side › Thor view |
| `Q` · `1`–`4` | Quality: next · Smooth / Balanced / Quality / Max |
| `F` | Corner info: USB / Wi-Fi, quality, pictures per second |
| `O` | Console screen: on › dark › off (control off) |
| `R` | Console at 60 Hz › 120 Hz (control off) |
| `F7` / `T` | Thor view: set up the console's buttons (`T` only with control off) |
| `H` / `F1` | Help |

With **Control: on**, the keyboard goes to the console, except `F6`, `F7`, `F8`, `F9`, `F10`, `F11`, `F12` and `Esc`. `Ctrl+V` pastes the PC's clipboard on the console.

### Gamepad keys

With *Keyboard: Gamepad* (`F6`), any key of the PC can press any button of the console. Open **More settings › Gamepad keys...**, click a button (A, L1, Start, left stick up...), then press the key you want. A key already used by another button swaps with it. **Set them all** asks every button in a row, **Reset** brings the default keys back. The keys are saved in `settings.json` on each PC, so a friend sets up their own keys on their own PC. `F6`–`F12` and `Esc` stay with Thor Mirror.

### Files

**`F12`** (or **Files** in the toolbar, while mirroring) opens the files panel:

- **Send files to the console**: pick one or several files on the PC (Windows file picker). They go into the folder shown in the panel: *Download* (`/sdcard/Download`) at first, or any folder you open, for example the ROM folder of an emulator on the SD card.
- **Get files from the console**: open a folder (*Download*, *Internal storage*, *SD card*), then click a file, or the arrow on the right of a file or a folder, to copy it to the PC in `Downloads\Thor Mirror` (*PC folder* opens it).
- Each transfer shows a progress bar and its speed, and can be stopped (✕). They go one after the other, keep going when the panel is closed (the *Files* button shows the %), and a file that already exists is never overwritten: the new one gets ` (2)` in its name.
- Files go through adb's own transfer protocol (the one of `adb push` / `adb pull`), over USB or Wi-Fi. Drag and drop is not used.

### Clipboard

- **Copy and paste** (needs *Control: on*): `Ctrl+V` in the window pastes the PC's text on the console. Text you copy on the console goes to the PC's clipboard by itself.

### Quality presets

| Preset | USB | Wi-Fi | Best for |
|---|---|---|---|
| Smooth | 6 Mbit/s | 3 Mbit/s | Weak Wi-Fi, most fluid |
| Balanced *(default)* | 16 Mbit/s | 8 Mbit/s | Everyday use |
| Quality | 30 Mbit/s | 14 Mbit/s | A sharp picture |
| Max | 50 Mbit/s | 24 Mbit/s | USB and a fast PC |

The picture is always recorded at the screen's own size. With both screens, the bitrate is shared (60 % top, 40 % bottom).

### Sound

| Choice | What happens | Needs |
|---|---|---|
| Console | The sound stays on the console | — |
| PC | The sound plays on the PC, the console is silent | Android 11+ |
| Both | The sound plays on the PC and on the console | Android 13+ |

Some apps forbid capturing their sound: they stay silent on the PC.

## Troubleshooting

> [!IMPORTANT]
> **Windows Defender removes `ThorMirror.exe`** (for example `Behavior:Win32/DefenseEvasion.A!ml`)? This is a false alert: Thor Mirror is not code-signed yet, and it starts adb in the background and sends commands to your console, which Defender's behavior detection can mistake for malware. All the code is in this repository and the package is built by GitHub Actions from it.
> 1. *Windows Security › Virus & threat protection › Manage settings › Exclusions › Add an exclusion › Folder*, and pick the Thor Mirror folder.
> 2. *Protection history* › the alert › *Actions › Restore*.
>
> Reports to Microsoft help remove the false alert for everyone: [submit the file](https://www.microsoft.com/wdsi/filesubmission) as a software developer or user. `SHA256SUMS.txt` in the zip lets you check that your files are the ones built by GitHub.
>
> Only a code-signing certificate makes the blue "Windows protected your PC" screen go away for good; Thor Mirror does not have one yet.

| Problem | Try |
|---|---|
| "No console found" / "Device not found" | Turn on USB debugging and accept the prompt on the console: see [Before you start](#before-you-start-turn-on-usb-debugging-once). Use a **data** cable. |
| Nothing over Wi-Fi | After the console restarts, plug it in by USB once. Check that both are on the same network. |
| Choppy picture | Choose *Smooth* or *Balanced* and use USB. Press `F` to see the frame rate (it is low on a still screen: that is normal). |
| No sound on the PC | Check that `thor-mirror-server.jar` is next to `ThorMirror.exe`. Some apps block sound capture. |
| Window too big or blurry | Delete `settings.json` next to the app. |
| Anything else | Open an [issue](../../issues/new/choose) and attach `thor_mirror.log` (next to the app). |

## Command-line options

Add them after `ThorMirror.exe` in a shortcut (*right click › Properties › Target*).

| Option | What it does |
|---|---|
| `--screen main\|bottom\|both` | Screen to show |
| `--layout stacked\|side\|thor` | Layout of both screens (`thor`: the whole console with its buttons) |
| `--quality smooth\|balanced\|quality\|max` | Quality preset |
| `--sound console\|pc\|both` | Where the sound plays |
| `--control on\|off` | Control from the PC |
| `--start` | Start right away, without the menu |
| `--usb-bitrate 30M` · `--wifi-bitrate 12M` | Override the preset's bitrate |
| `--serial <serial>` · `--ip <ip>` · `--adb <path>` | Pick a device, its Wi-Fi IP, or adb |
| `--list-screens` | List the console's screens |

### Thor view

With **Both screens**, choose the layout **Thor view + buttons**. Thor Mirror draws the console like the AYN Thor and reads its buttons live with Android's `getevent` tool (no extra install): X/Y/A/B in their colours, the D-pad, both sticks with their light rings, L1/R1 in front and L2/R2 behind, Select / Start at the top corners of the bottom screen, Home / Back at its bottom corners and the AYN button at the bottom in the middle. Pressed buttons light up with a ripple, the sticks move and the analog triggers fill up. It works over USB and Wi-Fi.

**Set up buttons:** if a button lights up in the wrong place or not at all (another firmware or console can send other codes), choose **Set up buttons** in the toolbar (*Both screens* or *More* list) or press `F7` and press each button when it is circled in gold: Home, Back, the AYN button, Select, Start, then A, B, X, Y, L1, R1, L3 and R3. Thor Mirror remembers them (`Space` skips a button, `Backspace` goes back to the default buttons, `Esc` cancels). The D-pad, the sticks and L2 / R2 are read from the gamepad's axes and need no setup.

**Console gamepad: Xbox mode / Standard mode:** the AYN Thor's gamepad has two modes in its own settings. Thor Mirror expects *Xbox mode*. If the console is in *Standard* mode, A and B (and X and Y) light up crossed: choose **Standard mode** in the toolbar's *More* list. Keyboard as a gamepad follows the same choice.

If a button of your console does not light up, its name is written to `thor_mirror.log`: open an issue with it, and it will be added.

## Limits (version 0.11)

- The picture comes from Android's own recorder: it restarts every 3 minutes (the next recording starts just before, so the picture goes on), and latency is a little higher than dedicated tools. *Planned: the picture through Thor Mirror's own program on the console.*
- Control: one finger (no pinch yet), keyboard keys, keyboard as a gamepad (F6); a real PC gamepad is not supported yet.
- Videos (`F10`): with both screens, one video per screen. The sound needs Android 13's playback capture (as for *Sound: PC*).
- Files (`F12`): only the shared storage (internal storage, SD card), as with a file manager; hidden files are not shown; nothing is deleted on the console from the PC.
- The update inside the app needs the GitHub repository to be public, and works with the installed version (the zip version opens the download page).

See the [changelog](CHANGELOG.md) for what changed in each version.

## How it works

```
 Console (Android)                                   PC (Windows)
 ┌───────────────────────────────┐   adb (USB/Wi-Fi)  ┌──────────────────────────┐
 │ screenrecord  → H.264 video   │ ─────────────────▶ │ PyAV decodes, pygame     │
 │ (one per screen)              │                    │ shows (one thread each)  │
 │ thor-mirror-server.jar        │ ◀── touch, keys ── │ mouse + keyboard         │
 │  · sound capture  → raw PCM   │ ── sound ────────▶ │ sounddevice plays        │
 └───────────────────────────────┘                    └──────────────────────────┘
```

`thor-mirror-server.jar` is a small Java program sent to `/data/local/tmp` and started with `app_process` at each connection, with the rights of the adb shell. It stops when Thor Mirror closes.

## Building from source

See [CONTRIBUTING.md](CONTRIBUTING.md). In short, on Windows:

- `local-test.bat` — downloads a portable Python and adb into `tools/` and opens the app (nothing installed on Windows).
- `build-server.bat` — builds `thor-mirror-server.jar` (downloads a portable JDK and Google's Android build tools the first time; you accept Google's license yourself).
- `build.bat`, or the **Build the .exe** button — makes the Windows package.
- GitHub Actions builds everything on each `v*` tag and publishes a Release.

## Credits

- Written by **Akizek**. Developed with the help of AI (Claude).
- Parts of the console program (`FakeContext.java`, `AudioCapture.java`: how the sound is captured; in `Power.java`, how the screens are turned off; in `Apps.java`, how app icons get an application context) are adapted from [scrcpy](https://github.com/Genymobile/scrcpy) by Genymobile and Romain Vimont, under the Apache License 2.0 — see [`licenses/scrcpy-Apache-2.0.txt`](licenses/scrcpy-Apache-2.0.txt). Everything else is Thor Mirror's own code.
- Built with [PyAV](https://github.com/PyAV-Org/PyAV), [pygame](https://www.pygame.org/), [NumPy](https://numpy.org/), [python-sounddevice](https://github.com/spatialaudio/python-sounddevice) and Google's **adb**. The Windows package includes their notices (`THIRD-PARTY-NOTICES.txt`, `licenses/`).

Thor Mirror is an independent project, not affiliated with or endorsed by AYN, Google or the scrcpy project.

## Support

Thor Mirror is free. If it is useful to you, you can support its development on [Ko-fi](https://ko-fi.com/akizek) ☕

## License

[MIT](LICENSE) © Akizek
