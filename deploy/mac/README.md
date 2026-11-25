# Updating Macs that already have the app

The installed Mac app (`/Applications/YouTube OBS Server.app`) runs `Contents/Resources/app.py` with its own Python. These scripts update that file, check the app, and put the original back if needed. They run on the Mac; from another computer, send them over SSH.

| Script | What it does |
|---|---|
| `install.sh <sha256>` | Installs `/tmp/ytobs-new-app.py` as the app's `app.py` after checking its checksum. Keeps the original as `app-2.1.0-original.py` in the settings folder, restarts the app through its sign-in job, and puts the original back by itself if the app isn't running 25 seconds later. |
| `restore_original.sh` | Puts the original 2.1.0 `app.py` back and restarts the app. |
| `check_log.sh [lines]` | Is the server answering, how long the app has run, which `app.py` is installed, and the end of `app.log`. Read-only. |
| `remove_old_copies.sh` | Moves extra copies of the app (anything outside `/Applications`) to the Trash. |
| `snapshot.sh` | Memory and CPU of the app and of OBS right now. Read-only. |
| `make_dmg.sh <version> <sha256> [source.dmg]` | Makes `YouTubeOBSServer-<version>.dmg` for a release from an existing release's app bundle (own Python + launcher) with the new `app.py`, version and ad-hoc signature. Works in `/tmp/ytobs-dmg`; installs nothing. |
| `mem_sampler.py PORT MINUTES INTERVAL LOAD` | Records memory, CPU, threads and open files over time, optionally with LOAD small requests per second, to check for leaks. Run it with the app's Python: `"/Applications/YouTube OBS Server.app/Contents/MacOS/python3" -I mem_sampler.py 8081 12 30 0`. |

## From a Windows PC (PowerShell)

Replace `user@mac` with the Mac's SSH address. `cmd /c` keeps the files byte-for-byte; `tr -d '\r'` removes Windows line endings.

```powershell
$sha = (Get-FileHash app.py -Algorithm SHA256).Hash.ToLower()
cmd /c "ssh user@mac ""cat > /tmp/ytobs-new-app.py"" < app.py"
cmd /c "ssh user@mac ""tr -d '\r' | bash -s $sha"" < deploy\mac\install.sh"
cmd /c "ssh user@mac ""tr -d '\r' | bash -s"" < deploy\mac\check_log.sh"
```

## Notes

- The install closes every running copy first, including one opened by hand; otherwise a new copy hands over to the old one and exits.
- The app's sign-in job is `com.youtubeobs.server` (`~/Library/LaunchAgents/com.youtubeobs.server.plist`).
- After an update, OBS sources pick up the new page the next time they reload (a scene switch with "Refresh browser when scene becomes active", or right-click → Refresh).
