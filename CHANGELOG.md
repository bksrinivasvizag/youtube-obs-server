# Changelog

## Unreleased

- **Right-click menu** (Cut, Copy, Paste, Select all) in every text box of the app, including **Play a YouTube link**.

## 2.1.10

- **A channel's live address works everywhere a link goes**, with the channel's name: `https://www.youtube.com/channel/UC…/live` (or `youtube.com/@handle/live`) pasted in Now playing, the phone remote, a control link, a schedule item or a route is saved by the channel's ID and plays whatever the channel streams live now, so it keeps working when a broadcast ends and the next one gets a new link (YouTube often does this every day). Recent, Now playing, the schedule and routes show the channel's name instead of its `UC…` ID: a channel that is a route takes the route's name at once, any other is looked up on YouTube in the background. Channels saved in Recent by older versions get their name the next time they're played from the app.
- **Hide or show a channel.** Channel live routes are the saved list of live channels (each saved by its channel ID). **Hide channel** in the Routes tab (**Hide** on the full control page) leaves a channel out of the channel lists: the phone remote, Now playing's "Play channel", the full control page's Play tab and the schedule's channel choice. Its OBS address, control links (`channel=/murlis`) and schedule items that play it keep working. **Show channel** (**Show**) puts it back. Hidden channels are marked in the Routes list, stay hidden when the route is edited, and are kept in exported route files.
- The hint under **Play a YouTube link** says that a channel's live link always plays what it streams now.

## 2.1.9

- **Fixed: a Mac couldn't restart or shut down while the app was hidden in the menu bar** ("Your Mac hasn't restarted because YouTube OBS Server failed to quit"). The app ignores Quit requests while hidden, so Vorssaint's Auto Quit can't stop the server, but it couldn't tell macOS's own Quit from Vorssaint's: the Mac app's Tk answered every Quit request itself, so macOS's "logging out / restarting / shutting down" notice never arrived. The app now receives Quit requests itself and reads the reason and sender macOS attaches. A Quit for log out, restart or shut down (or any Quit from macOS's loginwindow) quits at once; a Quit from Vorssaint or the Dock is still ignored while hidden. Affected every Mac version since 2.1.2.
- `app.log` names who sent each Quit (for example `com.vorssaint.utils`, or "macOS is restarting"), and `menubar.log` says whether the app reads Quit requests itself.

## 2.1.8

- **Quit button on the Mac.** The window has a **Quit** button beside Start/Stop server (it asks first while the server is running). Before, with "Show only in menu bar" on, Quit was only in the menu bar icon's menu, so the app couldn't be quit when the icon couldn't be found: ✕ only hides the window, and Quit requests from other apps are ignored while it is hidden. The bottom line of the window says how it works: "✕ hides the window; the server keeps running. To quit: Quit, or the menu bar icon → Quit".
- **Easier-to-see menu bar icon.** It stays full strength and shows a crossed-out TV while the server is stopped, instead of a dimmed TV that was easy to miss in a full menu bar.
- **Server starts and stops are written to `app.log`**, with what did it (app opened, at sign-in, the window's button, the menu bar menu, new settings), and why a start failed.
- **A busy port when the app opens is tried again for 30 seconds** ("Port 8081 busy, retrying…") before giving up, so a copy that is just quitting has time to let go of the port.
- `app --quit` on a Mac is logged as "asked to stop and close (--quit)" (it said "taskbar menu", which is Windows).

## 2.1.7

- **Fixed in-app updates on the Mac.** The updater keeps the previous `app.py` as `app-before-update.py`; it was copied read-only (like the app's own `app.py`), so the next update couldn't replace it and stopped with *Permission denied*. The backup is now replaced and kept writable. Macs on 2.1.6 or older still run the old updater: to update them once, make the old backup writable (`chmod u+w ~/Library/Application\ Support/YouTubeOBSServer/app-before-update.py`) or install the disk image.
- README: current macOS steps for a downloaded disk image ("Not Opened" → System Settings → Privacy & Security → **Open Anyway**; Control-click → Open no longer works on new macOS versions).

## 2.1.6

- **Remote: one Play button.** The link box has no Play of its own any more: a pasted link becomes the selection ("Next: YouTube link …") and the one Play at the bottom plays the link, a channel or a recent item, whichever is selected.
- **QR codes** for the phone remote and the full control page: a **QR** button on their rows on the Connect tab opens a large code to scan with a phone, with the address and the PIN to type. Made inside the app (no internet); the PIN isn't inside the code.

- **Add route: Channel live or A video or playlist.** For Channel live, paste the channel's @handle or link, its ID, or any video of the channel (a copied live broadcast link too): the app finds the channel, shows "✓ Channel: … · Live link: …", and fills in the name and path. The route then always shows what the channel has live, instead of one broadcast that ends. The same choice is in the full control page's route editor.

- **Start in FTB** (Settings → Auto run, on by default; also on the full control page): the app starts with switchable routes faded to black, so nothing plays until someone chooses. The schedule's catch-up is skipped at that start; later scheduled changes still play. Not after an update restart (app.log shows it), so updates never black out a stream. Fixed channel routes aren't affected.

- **FTB (fade to black):** a red **FTB** button fades OBS to black over a second and stops the channel (the YouTube player is unloaded, so no sound). It asks first in a clear pop-up, flashes while active, and pressing it again (after asking) plays the same thing again. On the remote (top row), in the app window's header beside Start/Stop server, on the full control page, and as a control link (`black=1` / `black=0`). Playing anything ends it.
- **Remote: hide or fold the lists.** **Link**, **Channels** and **Recent** buttons beside the title hide or show those sections, and a small ▾ arrow on each heading folds its list. Each phone or OBS dock remembers its choice; ↑/↓ skip hidden lists. When the title row needs two lines, both lines are centered.
- **OBS dock keeps working when the network address changes.** The Connect tab shows the dock address `http://127.0.0.1:<port>/control`. When the remote is opened on the computer running the app through its network address (for example a dock set to `192.168…`), it shows a note with the `127.0.0.1` address and a Copy button. The full control page lists the `127.0.0.1` links too.
- Connect tab: the phone remote row has a list of all this computer's network addresses; pick one, then **Copy** or **Open** it (the choice is kept). Slimmer link rows, so everything fits the window, including the Stream Deck section.

## 2.1.5

- **New remote page (phone and OBS dock):** a compact layout made for narrow OBS custom browser docks and phones. A slim Now playing bar at the top, "Play a YouTube link" above the lists, and Channels and Recent each scrolling in their own box.
- **Select, then Play:** tapping a channel or recent item only selects it; it plays when **Play** in the bottom bar is pressed, so a stray tap never changes what's live. Clear (or tapping it again) cancels. "Already playing" for what's on air. Keys: ↑/↓, Enter, Esc.
- The page fits the dock or phone screen (only the lists scroll), keeps its scroll position and selection through updates, and shows a banner when it can't reach the app. A "YOUTUBE / OBS – Remote" title line at the top; the link box says "Paste YouTube link here".
- **Full control page** at `/admin`: Play, Routes, Schedule and Settings tabs for phones and other computers on the network. Everything the app window can change except the port and network access. Opens without a PIN on the computer running the app; other devices need the new **admin PIN** (Settings → Server), which must differ from the remote PIN. The page refuses requests from other websites. The link is on the Connect tab.
- Settings tab: **Updates** moved to the right column, so the left column (server, PINs, text size, data) is no longer cut off at the bottom of the window.

## 2.1.4

- **"Stop server and close" in the Windows taskbar menu:** right-click the app's taskbar button to stop the server and quit without opening the window. It runs `YouTubeOBSServer.exe --quit`, which asks the running copy to stop and close.
- **How to close the app** is shown at the bottom of the window (Windows and Linux). Status messages appear there for 5 seconds, then the line comes back.
- The bottom row of the window (messages, version, Update button) is no longer cut off when the window is short.

## 2.1.3

- **Close button on Windows and Linux:** while the server is running, closing the window now sends it to the taskbar without asking, so OBS and the phone remote keep working. With the server stopped it quits, as before. The Mac is unchanged.

## 2.1.2

- **Fixed https on the Mac app.** Its built-in Python has no trusted-certificate list of its own, so update checks, channel `@handle` look-ups and video titles failed with `CERTIFICATE_VERIFY_FAILED`. The app now also uses macOS's own list (`/etc/ssl/cert.pem`). Macs on 2.1.1 can't fetch this update by themselves; install it once with the disk image or `deploy/mac/`.

## 2.1.1

- **Updates from GitHub Releases:** a daily check, "Update to x.y.z" in the window, Settings and the Mac menu bar, one-click install (or automatically at 03:00), checksum checks, and automatic roll back on the Mac and Linux if a new version doesn't start. The Windows installer starts the app again after an update.
- The window is a little taller by default (750 instead of 700 points), so Settings fits.
- **macOS menu bar icon** with status, what's playing, Open Window, Open Phone Remote, Copy OBS URL, Start/Stop Server, Show Only in Menu Bar and Quit. "Show only in the menu bar" is on by default on a Mac.
- **Works with Vorssaint's "Auto Quit":** the hidden window stays open but invisible, and while hidden the app ignores Quit requests from other apps. Quit in the menu, logging out and shutting down still quit it.
- **Text size** setting (100–200%) with ⌘/Ctrl +, − and 0 shortcuts; Macs start at 130%.
- **Video quality** setting: Automatic, 4K, 1440p, 1080p, 720p, 480p, 360p.
- OBS pages check for route changes **every second** (was 3 seconds) and switch straight away.
- **Refuses a busy port** on macOS and Linux, where another program could otherwise keep answering OBS on `127.0.0.1`.
- Finds the old hand-made `server.py` setup (LaunchAgent `com.youtube.obs.server`) and offers to turn it off.
- `app.log` in the settings folder records starts, quits and ignored Quit requests.
- Tests in `tests/`, and Mac update scripts in `deploy/mac/`.

## 2.1.0

- **Schedule tab:** switch a route automatically at set times and days, with catch-up when the app starts.

## 2.0.0

- Route editor, phone remote with PIN, OBS switching without a refresh, player options, auto run, control link, installers for Windows, macOS and Linux, and settings carried over from 1.0.

## 1.0

- First packaged app: fixed channel routes and one selectable video.
