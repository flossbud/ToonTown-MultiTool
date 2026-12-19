# Windows installer

Inno Setup 6 script that wraps the PyInstaller onedir build into a wizard
installer. Built by CI on every tag; local builds for testing follow the
steps below.

## Prerequisites

- Windows 10/11 (or Wine on Linux, but CI is the reference build env)
- Inno Setup 6: `choco install innosetup` or download from
  https://jrsoftware.org/isinfo.php
- A completed PyInstaller build at `dist\ToonTownMultiTool\`

## Build the PyInstaller payload

From the repo root, on Windows:

```
pip install -r requirements.txt pyinstaller
pyinstaller --noconfirm ToonTownMultiTool.spec
```

## Build the Roll Call windows

Setup carries its own install / update / uninstall windows ("Roll Call",
`utils/rollcall/`), a small separate PyInstaller build. Build it before
ISCC; without `dist\rollcall\rollcall.exe` the installer compiles with the
stock wizard only (ISCC prints "rollcall build not found", and CI refuses
such a Setup).

```
pyinstaller --noconfirm rollcall.spec
dist\rollcall\rollcall.exe --self-check
```

Use `/RCWIZARD` to open Inno's stock wizard. Production Setup, Updater and
uninstallers ignore `/RCARGS`. For desktop tests only, compile both installers
with `/DRollcallTestArgs=1` and the same app and Roll Call payloads. Keep
these files out of release artifacts. Each test binary and its uninstaller
write `[Setup] test arguments compiled in` to the Inno log.

On a disposable clean Windows test machine with Python 3.12 on PATH, run
this from the checkout in an ordinary user's PowerShell 7 session. Use
paths without spaces for the screenshots. Add `-Beta` for the beta pair.

```powershell
pwsh -NoProfile -File scripts/rollcall_windows_check.ps1 -Phase all -Setup C:\S12\DesktopCheck-Install.exe -Updater C:\S12\DesktopCheck-Update.exe -Out C:\S12\logs
```

The script installs, repairs, updates and removes the test application.
An elevated session can also exercise the machine-wide case separately.

```powershell
pwsh -NoProfile -File scripts/rollcall_windows_check.ps1 -Phase all-users -Setup C:\S12\DesktopCheck-Install.exe -Out C:\S12\admin-logs
```

A test window accepts `/RCARGS=--auto`. For a failed copy or cancellation
the script adds `--test-fail-at 500` or `--test-cancel-at 300` inside the
same quoted argument. These three forms are the entire elevated list.
Screenshots via `--shots` are available only at the player's level. The
desktop job reports any skipped level checks as warnings.

## Build the stable installer locally

Source the GUIDs from `guids.env`, then run ISCC:

```
for /f "tokens=1,* delims==" %A in (packaging\windows\guids.env) do set %A=%B
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" ^
  /DMyAppVersion=vDEV ^
  /DMyAppName="ToonTown MultiTool" ^
  /DMyAppId=%STABLE_APPID% ^
  /DMyAppFlavor=stable ^
  /DConfigDirName=toontown_multitool ^
  /DOutputBaseFilename=ToonTownMultiTool-Setup-vDEV ^
  packaging\windows\installer.iss
```

Output: `packaging\windows\Output\ToonTownMultiTool-Setup-vDEV.exe`

## Build the beta installer locally

```
"%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" ^
  /DMyAppVersion=vDEV-a ^
  /DMyAppName="ToonTown MultiTool Beta" ^
  /DMyAppId=%BETA_APPID% ^
  /DMyAppFlavor=beta ^
  /DConfigDirName=toontown_multitool_beta ^
  /DOutputBaseFilename=ToonTownMultiTool-Setup-vDEV-a ^
  packaging\windows\installer.iss
```

The beta build additionally requires a `.beta_flavor` sentinel file at
`dist\ToonTownMultiTool\.beta_flavor` so `utils.build_flavor.is_beta()` returns
true at runtime. CI drops this automatically; locally do:

```
type nul > dist\ToonTownMultiTool\.beta_flavor
```

## Smoke-test the installer silently

```
ToonTownMultiTool-Setup-vDEV.exe /VERYSILENT /SUPPRESSMSGBOXES ^
  /DIR=%TEMP%\ttmt-test /LOG=%TEMP%\install.log
"%TEMP%\ttmt-test\ToonTownMultiTool.exe" --self-check
"%TEMP%\ttmt-test\unins000.exe" /VERYSILENT
```

## SmartScreen

The installer is unsigned. Users will see "Windows protected your PC" on first
download. They click "More info" then "Run anyway". This is the same trust posture
as the existing zipped EXE. See the parent spec for code-signing options.
