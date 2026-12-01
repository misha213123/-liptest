# Auto-Clipper Desktop for Windows

The desktop setup is a small Windows x64 launcher. It reuses the existing Git checkout, Python environment, FFmpeg and settings, or clones the public `main` branch to a per-user folder on a new installation. The existing app opens in an Edge/Chrome app window using a dedicated persistent browser profile.

- Desktop shortcut: starts the local app. If the managed server is already running, it opens the current version without changing files.
- Start Menu > Auto-Clipper > Auto-Clipper - Update and restart: confirms shutdown of an idle managed server, then runs `git pull --ff-only origin main` and starts again.
- Updates are skipped for dirty tracked files; no reset, clean or forced checkout is used.
- Missing requirements are installed through Windows Package Manager after confirmation, and Python requirements are checked on first launch or when requirements.txt changes. Existing config.json, .env, clips, downloaded models, and .venv are not deleted.
- Desktop server listens only on 127.0.0.1:3000. Shutdown uses a random local session token and refuses known active jobs. Finish all transfers and other tasks before restarting.
- Logs: output/desktop-server.log and output/desktop-server-error.log. App browser storage is separate from previous browser profiles.

This launcher does not add GPU cloud hosting, does not embed API keys, and is not an offline bundle. Internet is required for initial downloads and repository updates. The executable is unsigned; verify its source/checksum before running.

Build from desktop/launcher on Windows or with Go cross-compilation:
```sh
GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags '-s -w -H=windowsgui' -o Auto-Clipper-Setup.exe main.go
```
