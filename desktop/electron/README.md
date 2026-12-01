# Auto-Clipper Studio — Electron

Windows x64, own Chromium window (no Edge/Chrome launcher). The installer contains the desktop UI host; it reuses the saved repository path from the previous launcher in %LOCALAPPDATA%/AutoClipperDesktop/settings.json, or selects/clones the project if needed. No API keys, videos or AI models are bundled.

On first launch, stop any old manually launched server on port 3000. Existing managed local server can be reused. In the native menu choose Auto-Clipper > Обновить из GitHub for a fast-forward update of main, after finishing all jobs and queues. Local Git changes are never force-reset. The Electron shell itself is updated by installing a newer installer, not by git pull.

The Chromium storage/profile is separate from previous Edge/Chrome profiles; browser-only visual presets are not automatically migrated. Existing config.json, .env, source media, finished video and models remain in the project directory. Server stays running when the window closes, and the app refuses to close or update during known active jobs. External website links may use the system browser on confirmation.

Local build (Windows PowerShell):
```powershell
cd desktop/electron
python .\make_icon.py
npm install --no-audit --no-fund
npm run dist
```

Setup: desktop/electron/dist/Auto-Clipper-Studio-Setup.exe. Unsigned Windows installer. Cloud GPU deployment is not included.
