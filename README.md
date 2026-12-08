# YouTube OBS Server

## Download YouTube OBS Server 2.1.10

| Computer | Download |
|---|---|
| **Windows** | [YouTubeOBSServer-Setup-2.1.10.exe](https://github.com/bksrinivasvizag/youtube-obs-server/releases/download/v2.1.10/YouTubeOBSServer-Setup-2.1.10.exe) |
| **Mac** (new install; the app then updates itself to the newest version) | [YouTubeOBSServer-2.1.9.dmg](https://github.com/bksrinivasvizag/youtube-obs-server/releases/download/v2.1.10/YouTubeOBSServer-2.1.9.dmg) |

Checksums are in `SHA256SUMS.txt` on the [Releases page](https://github.com/bksrinivasvizag/youtube-obs-server/releases/latest), where newer versions appear.

A small desktop app that serves YouTube live channels, videos and playlists at simple local web addresses (for example `http://127.0.0.1:8081/peace`) for OBS Browser sources, with a phone remote to change what plays. Serving the YouTube player from a local page avoids YouTube's embed error 153 in OBS.

It runs on Windows, macOS and Linux, and needs only Python 3.10+ and its standard library (Tkinter for the window).

## Features

- **Routes:** each route is a web address on this computer that OBS can show: a channel's current live stream, a video, or a playlist. Add, edit, reorder, import and export them. When adding a route choose **Channel live** (paste the channel's @handle or link, its live address like `https://www.youtube.com/channel/UC…/live`, its ID, or any video of the channel — even a copied live broadcast link — and the app finds the channel and shows its live link) or **A video or playlist**.
- **Saved live channels:** the Channel live routes are the list of live channels, saved by channel ID, that the phone remote, Now playing and the schedule offer. **Hide channel** leaves one out of those lists without deleting it; **Show channel** puts it back.
- **Switchable routes:** change what `/youtubelink` (or any route marked "Switchable") plays from the app, a phone, a Stream Deck or a schedule. OBS switches within about a second, without refreshing the source.
- **Phone remote** at `http://<this computer>:<port>/control`, protected by a PIN. Also works as an OBS dock.
- **Full control page** at `http://<this computer>:<port>/admin`: routes, schedule, player options, PINs and updates from any device on your network, protected by a separate admin PIN.
- **Schedule:** switch a route to a channel or link at set times and days.
- **Player options:** autoplay, start muted, controls, loop, captions, and **video quality** (Automatic, 4K, 1440p, 1080p, 720p, 480p, 360p).
- **Text size** from 100% to 200%.
- **macOS menu bar icon**, with the option to live only in the menu bar.
- **Updates** from this repository's GitHub Releases, installed with one click (or automatically at 03:00), with automatic roll back on the Mac and Linux if a new version doesn't start.
- **Auto run** at sign-in, single copy only, and a log of starts, quits and updates (`app.log`).

## Install

### Windows

Run `YouTubeOBSServer-Setup-<version>.exe` (from the Releases page, or build it: see [Build the installers](#build-the-installers)). If an older version is installed, it upgrades it in place.

| Option | What it does |
|---|---|
| Install for all users / just for me | All users goes to Program Files and needs admin. Just for me needs no admin. |
| Desktop shortcut | Adds a shortcut to the desktop. |
| Launch automatically when I sign in | Starts the app at sign-in, minimized, with the server running. You can change it later under Settings → Auto run. |
| Allow phones and other computers on my network | Adds a Windows Firewall rule for private networks (all-users installs only). |

Windows may show "Windows protected your PC" because the installer isn't code-signed: choose **More info → Run anyway**.

### macOS

Open `YouTubeOBSServer-<version>.dmg` and drag **YouTube OBS Server** onto **Applications**. The released disk image is for Apple Silicon Macs (M1 and later). Turn on auto run in the app under Settings → Auto run. To update a Mac that already has the app, use **Update** in the app (or see [`deploy/mac/`](deploy/mac/)); a downloaded disk image isn't needed for that.

The app isn't notarized by Apple, so the first time macOS says **"YouTube OBS Server" Not Opened**:

1. Press **Done** (not Move to Bin).
2. Open **System Settings → Privacy & Security**, scroll down to *"YouTube OBS Server" was blocked…* and press **Open Anyway**, then enter the Mac's password and press **Open**. (On macOS 14 and older, Control-clicking the app and choosing **Open** also works.)

Or, in Terminal: `xattr -dr com.apple.quarantine "/Applications/YouTube OBS Server.app"` (if it reports *Permission denied* for files inside the app, run `chmod -R u+w` on the app first). This is needed only once per install from a downloaded disk image; in-app updates never trigger it.

### Linux

```
bash installer/linux/install.sh            # add --autorun to start it at sign-in
```

It needs Python 3.10+ and Tkinter (`sudo apt install python3-tk`), installs for your user only (no admin), and adds an applications-menu entry.

### Run from source (any system)

```
python app.py               # window + server
python app.py --headless    # server only, for a computer without a screen
```

Settings are saved in `%APPDATA%\YouTubeOBSServer` (Windows), `~/Library/Application Support/YouTubeOBSServer` (macOS) or `~/.config/YouTubeOBSServer` (Linux).

## Uninstall

- **Windows:** Settings → Apps → YouTube OBS Server → Uninstall, or **Uninstall YouTube OBS Server** in the Start menu. It removes the app, its shortcuts, the auto-run entry (even if you turned it on inside the app) and the firewall rule, then asks whether to delete your saved routes and settings too.
- **macOS:** double-click **Uninstall YouTube OBS Server.command** in the disk image (also in this repository at `installer/macos/Uninstall.command`). It stops the app (including a copy hidden in the menu bar), removes its sign-in entry and the app, and asks before deleting your settings and logs.
- **Linux:** `bash ~/.local/share/youtube-obs-server/uninstall.sh`. Add `--delete-settings` to remove settings without asking.

## Use it with OBS

1. Open the app. The server starts by itself and the header shows **Running**.
2. On the **Connect** tab, choose a route and press **Copy**.
3. In OBS: Sources → **+** → **Browser**. Paste the URL and set the size to 1920 × 1080. Tick **Control audio via OBS** to mix the sound in OBS.

The default routes:

| Route | Shows |
|---|---|
| `/youtubelink` | The selected video. Change it from **Now playing**, the phone remote, a control link or the schedule. |
| `/peace`, `/orc`, `/music`, `/awakening`, `/murlis`, `/shantisarovar`, `/telugumurli`, `/Avyaktmurlis` | That channel's current live stream |

`http://127.0.0.1:8081/` lists every route.

## Change what plays

- **In the app (Now playing tab):** paste a link and press **Play**, pick a channel and press **Play channel**, or double-click a recent item.
- **A live channel by its live address:** paste the channel's live address, for example `https://www.youtube.com/channel/UCQ8kxAu_on_YzVPMjB03rqA/live` (or `https://www.youtube.com/@handle/live`), wherever a link goes: Now playing, the phone remote, a control link, the schedule or a route. It's saved by the channel's ID, shown with the channel's name, and always plays what the channel streams live now. A broadcast's own link (`watch?v=…` or `youtube.com/live/…`) is only that one broadcast: when it ends YouTube gives the next one a new link (often every day), and the saved link stops working. For a route, **Channel live** finds the channel from such a broadcast link too.
- **From a phone:** on the **Connect** tab press **QR** next to the remote link and scan the code with the phone's camera (or type the link, for example `http://192.168.1.20:8081/control`), then enter the PIN once. Paste a link, or tap a channel or recent item, to select it, and press **Play** in the bar at the bottom: one Play for all three. Tapping only selects, so a stray tap never changes what's live; tap the item again, or press **Clear**, to cancel.
- **From an OBS dock:** in OBS choose **Docks → Custom Browser Docks…**, add `http://127.0.0.1:8081/control` (use this computer's port; the address is also on the **Connect** tab) and press **Apply**. Use `127.0.0.1`, not the computer's network address (`192.168…`): it keeps working when the network address changes, and needs no PIN. If the remote is opened on this computer through its network address, it shows a note with the `127.0.0.1` address to use instead. Keys: ↑/↓ select, Enter plays, Esc clears.
- **Hide a channel from the lists:** in the Routes tab select a channel and press **Hide channel** (on the full control page: **Hide** on its row). It disappears from the phone remote's Channels list, Now playing's "Play channel", the full control page's Play tab and the schedule's channel choice, for everyone. Its OBS address (`/murlis`), control links and schedule items that already play it keep working. Hidden channels are marked "hidden" in the Routes list; **Show channel** (**Show**) puts one back. Only the app and the full control page can do this, not the phone remote's PIN.
- **Hide or fold the lists:** the **Link**, **Channels** and **Recent** buttons beside the title hide or show those sections; the small ▾ arrow on each heading folds its list away. Each phone or dock remembers its choice. When the title and buttons need two lines, both are centered.
- **FTB (fade to black):** the red **FTB** button at the top asks first, then OBS fades to black over a second and the channel stops (no picture, no sound). While it's active the FTB button flashes. Press FTB again (it asks again) to play the same thing, or play anything else. The app window has the same FTB button in its header, beside Start/Stop server; the full control page has it on the Play tab; a control link can do it too (`/set?route=/youtubelink&black=1`, or `black=0` to play again). Playing anything, including the schedule, ends it.
- **Start in FTB** (Settings → Auto run, on by default): when the app starts, switchable routes start faded to black, so OBS shows black and nothing plays until someone plays something or presses FTB. At that start the schedule doesn't catch up on what was missed (later scheduled changes still play). After the app restarts itself for an update it doesn't fade to black, so an update never interrupts a stream. Channel routes like `/peace` aren't affected.
- **From a Stream Deck or shortcut:** use the control link from the Connect tab, for example
  `http://127.0.0.1:8081/set?route=/youtubelink&pin=1234&link=VIDEO_ID`
  or `channel=/murlis` instead of `link=`. On a Stream Deck, use **Website** with **GET request in background**.
- **On a schedule (Schedule tab):** add an item with a time, days, the route and what to play.

Only switchable routes can be changed this way; by default that's `/youtubelink`.

## Settings

- **Server:** port (default 8081), "Allow phones and other computers on my network", remote PIN (4–12 letters or numbers; empty for no PIN), and admin PIN for the full control page (empty: only this computer can open it).
- **Text size:** 100–200%. Shortcuts: ⌘/Ctrl **+**, **−**, and **0** to reset. Macs start at 130%, because Tk on macOS draws 1 pixel per point.
- **Player:** play automatically, start muted, show player controls, loop, captions, update OBS automatically, and **video quality**. YouTube picks its quality from the player's size, so a fixed quality gives the player that size and scales it to fill the page. YouTube still goes lower when the internet is slow, and can't go higher than the stream offers.
- **Auto run:** launch at sign-in, start the server when the app opens, start minimized, ask before quitting, and (macOS) show only in the menu bar.
- **Updates:** check for a new version once a day, install new versions automatically at 03:00, **Check now** and **Install**.

## Updates

Once a day (and when you press **Check now**), the app asks GitHub for the [latest release](https://github.com/bksrinivasvizag/youtube-obs-server/releases/latest) of this repository. The request carries only the app's name and version. You can turn the daily check off in Settings → Updates.

When a newer version exists, **Update to x.y.z** appears in the window, in Settings → Updates and in the Mac menu bar menu. Clicking it asks first, then:

| Installed as | What happens |
|---|---|
| Windows installer | Downloads `YouTubeOBSServer-Setup-x.y.z.exe`, checks it against `SHA256SUMS.txt`, quits, and runs it silently. The installer starts the app again. |
| Mac app (`.dmg`), Linux install | Downloads `app.py`, checks its checksum and version, keeps the current file as `app-before-update.py` in the settings folder, replaces it, and restarts. If the new version doesn't answer within a minute, the previous version is put back and started again. |
| Anything else (running from source, other builds) | Opens the release page. |

The restart takes a few seconds; video already playing in OBS keeps playing. With **Install new versions automatically at 03:00** on, it updates by itself at that time without asking. Every step is written to `app.log`.

A release must contain `app.py`, `YouTubeOBSServer-Setup-<version>.exe`, `YouTubeOBSServer-<version>.dmg` and `SHA256SUMS.txt`, and be tagged `v<version>`.

## Full control page

Open `http://<this computer>:<port>/admin` (the link is on the **Connect** tab) to change everything from a phone, tablet or another computer on the same network:

- **Play:** what plays on each switchable route (a link, a channel live, or a recent item), and clear the recent list.
- **Routes:** add, edit, delete and reorder routes, mark them switchable, hide or show channels in the channel lists, and copy their OBS addresses.
- **Schedule:** turn the schedule on or off, add, edit, delete, switch on or off and play items now.
- **Settings:** player options and video quality, the remote PIN, the admin PIN, and update options.

The port and network access are changed only in the app itself, because changing them would cut the page off.

**Who can use it:** on the computer running the app, no PIN is asked. Phones and other computers need the **admin PIN**, which is set in the app under Settings → Server and must be different from the remote PIN. People with only the remote PIN can change what plays, nothing else. Without an admin PIN, only the computer running the app can open the page. Five wrong PINs block that device for a minute, and the page refuses requests from other websites.

## Closing the window (Windows and Linux)

- **Minimize button (–):** sends the window to the taskbar.
- **Close button (✕) while the server is running:** also sends the window to the taskbar, without asking. The server keeps running, so OBS sources and the phone remote keep working. Click the app in the taskbar to open it again.
- **Close button (✕) with the server stopped:** quits the app. To quit while the server is running, press **Stop Server** first, then close the window.
- **Windows taskbar menu:** right-click the app's taskbar button and choose **Stop server and close** to stop the server and quit in one step, without opening the window. (Shortcut or command line: `YouTubeOBSServer.exe --quit`.)
- The line at the bottom of the window shows both ways to close the app.

## macOS: the menu bar icon

A TV icon near the clock (a crossed-out TV while the server is stopped) has the server's state, what's playing, **Open Window**, **Open Phone Remote**, **Copy OBS URL**, **Start/Stop Server**, **Show Only in Menu Bar** and **Quit**. In System Settings → Menu Bar, macOS lists the icon as "python3".

With "Show only in the menu bar" on (the default on a Mac), the app has no Dock icon and closing the window only hides it; the server keeps running. To quit, press **Quit** in the window (beside Start/Stop server) or choose **Quit** in the icon's menu. The line at the bottom of the window says so.

- The hidden window stays open but invisible. Utilities such as **Vorssaint's "Auto Quit"** quit apps whose last window closes, which would stop the server.
- While hidden, the app also ignores Quit requests from other apps and the Dock (Vorssaint sends one when someone closes the window with the red button). A Quit from macOS logging out, restarting or shutting down always quits it, so the Mac never waits for it. The app reads who sent each Quit and why, and `app.log` names the sender.
- Can't find the icon (a full menu bar)? Open the app again from Applications: its window comes forward, with **Quit** in it.
- `app.log` in the settings folder records each start, each quit and why, each ignored Quit, and each server start and stop with what did it.

## Troubleshooting

- **"Port 8081 is in use":** another program uses the port. Close it, or choose another port in Settings and update the URLs in OBS. On a Mac this is often an old hand-made `server.py` (LaunchAgent `com.youtube.obs.server`); the app offers to turn it off. When the app opens and the port is busy, it keeps trying for 30 seconds first ("Port 8081 busy, retrying…"), so a copy that is just quitting has time to let go of it.
- **OBS shows nothing and the server is stopped:** `app.log` says when the server stopped and how (the window's button, the menu bar menu, new settings, or a port that stayed busy).
- **A phone can't open the remote:** the phone and computer must be on the same network; on Windows set the network to **Private** and allow the app in Windows Firewall.
- **A channel shows "This video is unavailable":** the channel isn't live. Right-click the source in OBS and choose **Refresh** once it is.
- **A live stream saved yesterday doesn't play today:** it was saved as one broadcast's link (`watch?v=…`), which ends; the channel's new broadcast has a new link. Play or save the channel's live address instead (`https://www.youtube.com/channel/UC…/live`), or a **Channel live** route.
- **YouTube's title and buttons show for a few seconds when switching scenes in OBS:** OBS reloads the source when "Refresh browser when scene becomes active" or "Shutdown source when not visible" is ticked. Untick both to keep the sources playing in the background.
- **The app stops by itself on a Mac:** check `app.log` in the settings folder for the reason.
- **An update didn't work:** `app.log` says why. On the Mac and Linux the previous version is put back by itself; it's also kept as `app-before-update.py` in the settings folder.
- **Nothing changes in OBS:** check that "Update OBS automatically" is on, or refresh the source.
- **No sound in OBS:** tick **Control audio via OBS** and check that "Start muted" is off.

## Build the installers

Build each one on its own operating system. (These scripts were made for 2.0 and haven't been tried with 2.1.1 yet.)

- **Windows:** Python 3.10+ and [Inno Setup 6](https://jrsoftware.org/isinfo.php), then `.\build_windows.ps1`. You get `dist\YouTubeOBSServer-Setup-<version>.exe` and a portable folder.
- **macOS:** Python 3.10+ and Xcode's command-line tools, then `bash build_macos.sh` for `dist/YouTubeOBSServer-<version>.dmg`.

## Update Macs that already have the app

The installed Mac app runs `Contents/Resources/app.py` with its own Python, so it can be updated by replacing that file. See [`deploy/mac/`](deploy/mac/).

## Tests

```
python tests/run_all.py
```

Each test uses temporary settings and free ports. Some open the window for a moment; the macOS parts are tested with a stand-in on other systems.

## Files

| Path | Purpose |
|---|---|
| `app.py` | The whole app: window, web server, phone remote, menu bar icon |
| `assets/` | App icon (PNG, ICO, ICNS) |
| `build_windows.ps1`, `installer/windows.iss`, `installer/version_info.txt` | Windows app and installer |
| `build_macos.sh`, `installer/macos/Uninstall.command` | macOS app, disk image and uninstaller |
| `installer/linux/` | Linux install and uninstall |
| `requirements-build.txt` | Build tools (PyInstaller, certifi) |
| `deploy/mac/` | Scripts to update and check Macs that have the app |
| `tests/` | Tests |
| `CHANGELOG.md` | What changed in each version |
