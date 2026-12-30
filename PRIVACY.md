# Privacy Policy

- **Project:** ToonTown MultiTool, by flossbud
- **Last updated:** 2026-12-20

## TL;DR

Nothing about you is sent to the developer. There is no telemetry, no analytics, no crash reporting. Your login credentials go directly to the official Toontown Rewritten or Corporate Clash servers and nowhere else.

To drive a toon in a window that is not focused, the app watches your keyboard and mouse while you play. Those keystrokes stay on your machine. They are never stored and never transmitted.

The app also downloads things that are not about you: game patch files from the official game servers, toon portrait images, and the list of MultiTool releases when you check for updates.

The app can also show three Toontown community websites (ToonHQ, TTR Tracker and Big Brain Town) in a built-in browser. They are off until you turn one on. Once you do, that website sees what any website sees when you visit it, and it keeps its cookies on your machine. See [Site pages](#site-pages).

## About

- **Author:** flossbud
- **Privacy contact:** flossbud27@gmail.com
- **Project:** https://github.com/flossbud/ToonTown-MultiTool

## Where your data is stored

The app keeps everything in one configuration directory:

| Platform | Location |
|---|---|
| Linux | `$XDG_CONFIG_HOME/toontown_multitool`, or `~/.config/toontown_multitool` when that variable is unset |
| macOS | `~/Library/Application Support/toontown_multitool` |
| Windows | `%USERPROFILE%\.config\toontown_multitool` |

Beta builds (the `ttmt-beta` package and the Windows beta installer) use a separate directory ending in `_beta`, so a beta install never reads or writes your stable install's accounts and settings.

A small number of diagnostic files live in a cache directory instead: `$XDG_CACHE_HOME/toontown-multitool` or `~/.cache/toontown-multitool`. These are listed under [Diagnostic logs](#diagnostic-logs).

On Linux and macOS the configuration directory is created with restrictive POSIX permissions (`0700`), so other users on the same machine cannot open it or anything inside it. The files holding accounts, settings and credentials are also written `0600`. Some other files in it get your system's default mode and are protected by the directory alone; [How we secure your data](#how-we-secure-your-data) lists which. On Windows the files inherit your user's default NTFS ACLs.

## Data stored locally on your device

For each item below: what is stored, where, and *why*.

### Credentials

- **`accounts.json`.** For each account: its username, its label, its game and a random local ID, whether it has no saved password, and, after a rejected sign-in, that it was rejected and the server's message. No passwords. **Why:** so the credentials editor knows which accounts you've configured and so you can launch a toon with one click instead of re-typing your password every session.
- **`accounts.json.damaged`.** Only if the app could not read all of `accounts.json`: an exact copy of the file as it was, made before the app next saves it. Further copies are named `accounts.json.damaged.1` and so on. They are in the configuration directory and hold what the account list held, including usernames and labels, but no passwords. **Why:** so accounts the app could not read can still be recovered. They stay until you delete them, or until you delete the accounts in them (see [Your control over your data](#your-control-over-your-data)).
- **OS keyring entries (Linux and Windows).** Passwords are stored via the [`keyring`](https://pypi.org/project/keyring/) library in your operating system's native credential store: Secret Service or KWallet on Linux, Credential Locker on Windows. **Why:** so passwords stay encrypted at rest under your authenticated user session.
- **Encrypted vault (macOS only).** Passwords and Corporate Clash launcher tokens are stored in `vault.enc` in the configuration directory, encrypted with AES-256-GCM. The encryption key is stored next to it in `vault.key`, readable only by your user account. **Why:** the macOS build is currently ad-hoc signed, which means its code identity changes with every release. Keychain items are bound to that identity, so they would prompt you for approval again after every reboot and every update. Encrypting the file ourselves keeps credential access to a single Touch ID check per launch. See [How we secure your data](#how-we-secure-your-data) for the limits of this approach. When you first run a macOS build that has this vault, any passwords and launcher tokens already in your Keychain are moved into it, and the app asks macOS to remove the old Keychain items. It does not check that they went and does not try again, so an old item can stay. Deleting the account or clearing your passwords does not remove it. You can delete these items yourself in Keychain Access: their names start with `toontown_multitool`, or `ttmt-beta` for beta versions.
- **Corporate Clash launcher tokens.** Corporate Clash issues a launcher token in exchange for your password the first time you register an account. The app stores that token (in the OS keyring on Linux and Windows, in the vault on macOS) and uses it for subsequent launches. **Why:** so your Corporate Clash password does not need to be kept or re-sent after the first registration.
- **Passwords held in memory.** Used when the keyring is unavailable. The password is held in the app's memory and never written to disk. After one hour the app no longer uses it, but it is removed from memory only the next time the app looks it up, or when the app exits. A password you type for one launch without saving it is held the same way, and dropped as soon as that launch has read it.
- **`credentials.enc` (oldest Linux versions only).** The encrypted password file the app kept before it used the keyring. Its key comes from your machine ID and user ID, which other programs on the computer can read, so the file is not meant to stay. The app moves its logins to the keyring one by one, and overwrites and removes the file once every password reads back from there. If one cannot be saved in the keyring, the file stays and the app tries again at each start. Deleting an account takes its login out of the file too. A `credentials.enc.migrated` left by an older version of the app, or a `credentials.enc.tmp` left by a crash, is removed at start. **Clear stored credentials** removes all three. A copy of the file that you or a backup keep under another name is not removed.

### App preferences and gameplay state

- **`settings.json`.** App-level preferences (update-check toggle, chat-handling mode, theme, and similar). It also holds:
  - **`recent_toons`.** For each account, up to eight toons the app has seen you play, and which one you picked as that account's primary toon. Each record holds the toon's name, game, DNA string (which encodes appearance), laff, max laff, species, and accent color. **Why:** so the Launcher can show each account's primary toon as a real portrait, and so the Float UI accounts ring can draw those portraits without a game running. The records are deleted when you delete the account.
  - **`recent_launches`.** The accounts you launched most recently, by local ID. **Why:** so the Float UI radial menu can offer them again. An account is taken off this list when you delete it.
  - **`hotkey_bindings` and `hotkey_launch_slots`.** Your global hotkey chords, and which account each launch slot points to. **Why:** so your hotkeys survive restarts.
- **`keymaps.json`.** Your custom movement key sets. **Why:** so custom keymaps survive restarts.
- **`profiles.json`.** MultiTool no longer uses this file. Older versions kept five named session profiles in it: for each toon slot, the switches for enabled, movement mode, Keep-Alive and Rapid Fire. It names no account and no toon. If you have one, the app does not read, change or remove it; it stays until you delete it.
- **`toon_session.json`.** For each toon, keyed by `<game>::<toon_name>`: which key set it uses, whether it is set to no key set, and whether its counters are locked. **Why:** so each toon keeps its keys from one session to the next.
- **`arrange_state.json`.** The game windows you moved by hand: each window's ID, the ID of the process that owns it, and, for a window you dragged to another screen, that screen's ID. **Why:** so restarting MultiTool while your games are open leaves those windows where you put them. The IDs match nothing once the games have closed.
- **`toon_customizations.json`.** Per-toon appearance overrides keyed by `<game>::<toon_name>`: the chosen portrait icon and pose, card accent and body colors, and portrait styling (color, gradient, pattern, zoom, offset, rotation, outline, shadow). It also holds Corporate Clash race and species overrides applied when the game's own data can't disambiguate them. **Why:** so the toon cards you've customized look the same every session. Only these small style values are stored. No image data is written into this file.
- **Other `.damaged` copies.** The app keeps the same kind of copy of `settings.json`, `keymaps.json` and `toon_customizations.json` when it could not read all of one of them. A copy holds what that file held: for `settings.json`, that includes your recent toons and launches. **Why:** so your settings can still be recovered. The app does not remove these copies. A `.damaged` copy of `profiles.json` made by an older version also stays until you delete it. You can delete them at any time.

### Cached game art

- **`rendition_cache/`** inside the configuration directory. Toon portrait PNG files fetched from `rendition.toontownrewritten.com`, kept in two forms. Files named `<dna>__<pose>__<size>.png` count as fresh for 24 hours and are refetched after that. Under `toons/<game>/<toon>/`, each toon the app has seen has a folder holding a `manifest.json` (the toon's name and game, the DNA strings of its outfits, and a timestamp) and the images of its current and previous outfit. A toon that belongs to one of your launcher accounts gets its own folder, `toons/<game>/<start of the toon's name>_<code>/`, where the code is worked out from the account's local ID but is not the ID, and the folder name does not contain your username. If two games that MultiTool did not start have toons with the same name, the second one's folder is `toons/<game>/<start of the toon's name>--2/`. Those folders do not expire; they stay until you delete them. **Why:** so portrait images don't refetch on every UI redraw, and a toon's last complete outfit can be shown while a new one downloads.

### Diagnostic logs

- **`keyring-debug.log`** in the configuration directory. Keyring backend names, session and desktop environment info, probe timing, and account IDs truncated to 8 characters. Does **not** contain passwords or usernames. Rotates past 256 KiB. **Why:** to help diagnose credential-storage issues in packaged builds without a console, where output would otherwise be lost.
- **`faulthandler.log`** in the cache directory. Crash tracebacks written when the app receives `SIGSEGV`, `SIGBUS`, or `SIGABRT`. Contains Python stack frames and thread state, no user data. **Why:** a known interaction between Python 3.14 and PySide6 6.10 can crash during painting; a persistent log helps reproduce and fix it.
- **`inject_helper.log`** in the cache directory, macOS only. Diagnostic output from the helper process that delivers clicks to background game windows. **Why:** that helper runs outside the app, so its errors would otherwise be invisible.
- **`perf_trace.log`** in the cache directory. Written only when you set `TTMT_PERF_TRACE=1`. UI timing measurements, no user data.
- **Game output captures.** When the app launches a game it captures that game's own console output to a temporary file. These are deleted when the game exits normally and kept when it crashes, so the failure can be diagnosed. They contain whatever the game client printed. Your credentials are handed to the game through its environment, not its console, and the app masks the sensitive values when it echoes that environment to its own log.
- **Keystroke trace, off by default.** Setting `TTMT_INPUT_TRACE=1` before launching asks for a diagnostic trace. On Linux and Windows that alone turns it on, except on Windows while MultiTool runs as administrator. On macOS the app asks you in a window at startup, and the trace stays off unless you choose "Turn it on". While it is on, the app appends timing and routing lines to `input-trace.log` in its settings folder. On Linux and macOS only your user account can read that file; on Windows it has the permissions of the folder it is in. The app's start-up output says that the trace is on and where the file is, and so does the Logs page if you have that switched on. A line names a key only when MultiTool has sent that key to one of your game windows, which includes what you type into the game's chat box. Other key presses can leave a line with their time and no key name; on macOS that includes keys you press in other applications while a game window is open. `TTMT_INPUT_TRACE_FILE` moves the file: on macOS only to a place inside the settings folder, on Linux and Windows to any file you name. On Linux the app does not write to a regular file or pipe that belongs to another user. The trace exists to debug input problems that cannot be reproduced from code alone. It is not exposed in the interface and is never enabled by a normal install. The variable can be set by you or by any program running as you, which is why macOS asks. Nothing it writes is transmitted anywhere. Delete the file to remove it.

### Other files

- **`web-panels/`.** The built-in browser's data for each website you have switched on, cookies included. Described under [Site pages](#site-pages).
- **`instance.lock`.** A lock file that keeps a second copy of the app from starting on the same configuration. It holds the running copy's process ID, the program's name and your computer's hostname.
- **`wine-input-bridge/` (Linux, games running under Wine).** A small helper program the app builds there to deliver keys to a game running under Wine, and, while a helper is running, a `helper-<id>.json` file with the loopback port it listens on and a random token. **Why:** the token is what lets only MultiTool give the helper orders, and the file lets a later run stop a helper that a crash left behind.
- **X11 authority copy (Flatpak only).** Under Flatpak, the app copies your X11 authority cookie into its cache so it can start the game outside the sandbox. Written `0600`.

### Volatile, never persisted

- **Live toon state beyond the portrait fields.** Bank beans, current zone, and the list of game windows you have open are held only while the app is running and never written to disk. **Why:** to populate the toon cards for the windows you currently have open. The subset that *is* persisted (name, DNA, laff, max laff, species, accent) is described under `recent_toons` above.

## Keyboard and mouse input

This is the most privacy-sensitive thing the app does, so it is worth stating precisely.

To move a toon in a window that does not have focus, the app has to know which key you pressed in the window that does. It therefore observes keyboard and mouse input at the operating-system level while you play:

- **Linux:** the X11 RECORD extension, plus passive key grabs (`XGrabKey`) for movement keys and for the global hotkeys you configure. A grabbed hotkey is delivered by the X server to this app alone, so registering a hotkey does not widen what the app can see. While a Toontown Rewritten window is focused and "Strict keyset separation" is on, which is the default, the app can also take the whole keyboard (`XGrabKeyboard`) if that toon uses the WASD or arrow keys: every key you press then goes to MultiTool instead of the game, and MultiTool sends the game the keys meant for it. It gives the keyboard back when you leave the game window, when the game's chat is open, and within about two seconds if MultiTool stops responding.
- **Windows:** a low-level keyboard hook.
- **macOS:** a Quartz event tap. This is what the Input Monitoring permission authorizes. Single-key hotkeys with a modifier are registered with the system directly instead, and never pass through the tap.

Keys observed this way are re-sent to your background game windows through local operating-system calls. They are never sent over a network and never seen by the developer. They are not written to disk either, unless you deliberately turn on the diagnostic trace described under [Diagnostic logs](#diagnostic-logs).

**What is watched, and when.**

On **Linux and Windows** the hook exists only while a game window or the MultiTool itself is focused. Switch to your browser, and the hook is removed, so it cannot observe what you type there. Windows has one exception: if you leave the game while still holding down a key the app had taken over, the hook stays until you let go of that key, for at most 30 seconds. Without it, the held key would start typing in the window you switched to. During that time the hook also sees other keys you press; it lets them through untouched and sends them to no toon.

On **macOS** the event tap stays installed for as long as any game window is open, even while you are working in another application. Removing and reinstalling the tap on every focus change stalls typing across the whole system for a moment, which is the worse behavior. While you are outside the game, every keystroke passes through the tap untouched: nothing is recorded, nothing is stored, nothing is acted on, and the app's suppression list is emptied so it cannot swallow a key meant for another program. The tap is removed when the last game window closes. The one exception is the opt-in keystroke trace described above: while it is on, a key you press outside the game can leave a line with its time and no key name.

**The mouse.** Click Sync repeats the clicks you make in one game window in your other game windows. While a Click Sync group is running, meaning two or more toons are switched into it and their game windows have the same proportions, the app observes mouse button presses, releases and pointer movement for the whole desktop: through the X11 RECORD extension on Linux, a low-level mouse hook on Windows, and a listen-only event tap on macOS. It only observes. It never blocks or changes a click of yours. The capture is installed when the group starts running and removed when it stops: when you switch Click Sync off, a toon leaves the group, or a game window closes. Unlike the keyboard hook, it does not follow window focus, so while a group is running it also sees the pointer positions and clicks you make in other applications. A press that is not inside one of the group's game windows is dropped. Nothing about the mouse is transmitted, and nothing is stored, with one exception: the opt-in diagnostic trace described under [Diagnostic logs](#diagnostic-logs) also notes where in a game window a mirrored click landed.

The Float UI ring menu watches mouse presses the same way while the ring is open, and only then, so it can close when you click somewhere else.

The app does not take screenshots and does not read the pixels of any other application's window.

## Site pages

The app can show three Toontown community websites in a built-in browser, in a small window under a toon's strip or in a window of its own: ToonHQ (`toonhq.org`), TTR Tracker (`ttrtracker.com`) and Big Brain Town (`big.brain.town`). This is optional. The websites are not run by the developer, and what they do with what they receive is covered by their own privacy policies, not this one.

**What turns a site on.** No page of a site is loaded until you switch that site on. For ToonHQ and TTR Tracker that is the sign-in button on the card the site's window shows first, the **Connect** button under Settings, Sites, or choosing the site on the setup screen. Big Brain Town has no sign-in, so its switch under Settings, Sites, which puts its button on the strips, is what turns it on. That switch starts off.

**When pages load.** A site stays switched on across restarts. Once it is on, the app loads it for each toon whose game window is open. With "Load when a game starts" on, which is the default, this happens in the background as soon as the game window appears, before you open the site's window, and the page stays loaded for as long as that game is open. With it off, a site loads when you first open its window. Closing the game unloads its pages. Hiding a connected site's button from the strips keeps you signed in and unloads its background pages. While the button is hidden, a page loads only in a window you open yourself and unloads when you close it.

**What leaves your machine.** The same things a web browser sends when you visit that site: requests to the site and to whatever other servers its pages load from, carrying your IP address, the built-in browser's own details and the cookies those servers have set. Anything you type into a page, including your sign-in to the site, goes to that site as it would in a browser. MultiTool keeps no copy of it. Signing in to ToonHQ with Discord or Google does not work in the built-in browser; use email there. If you sign in to TTR Tracker with Discord, your Discord sign-in is kept in TTR Tracker's folder on your computer until you press Disconnect. Disconnect does not end the session at Discord; you can do that in Discord's own settings. Each window stays on its own site. The one exception is TTR Tracker's window, which can also open Discord and TTR Tracker's sign-in service, so you can sign in to TTR Tracker. A link to another website opens in your normal browser when you click it.

**TTR Tracker and your game.** TTR Tracker shows your toon by reading it from the game: its page connects to the game's Companion App port on your own computer (ports 1547 to 1554), as it does in a desktop browser. MultiTool lets TTR Tracker's pages do this and ties each of them to the game of its own toon. Toontown Rewritten still shows its own prompt asking whether to share your toon with the site. What the site does with your toon's data after you allow it is up to the site. Apart from this, pages are blocked from opening addresses on your computer or home network directly. This does not stop every indirect way: a page built to do so could still send something there.

**What the built-in browser refuses.** Downloads are cancelled. A page's requests for your camera, microphone, location, notifications, screen, files or a client certificate are refused, and no answer is remembered. Pages cannot read or paste from your clipboard on their own. Pages cannot install shared or service workers, which are scripts that run apart from the page.

**What is stored.**

- **`web-panels/<site>.<id>/`** in the configuration directory, one folder per site (`toonhq`, `ttrtracker`, `bigbraintown`), shared by every toon's copy of that site. The id is 16 random letters and digits made on your computer; it says nothing about you and is not sent anywhere. The folder holds the built-in browser's `storage` for the site (its cookies, which are kept between runs, and anything else the site saves in the browser) and its `cache`. **Why:** so a site you signed in to stays signed in, and its pages load quickly.
- **In `settings.json`.** For each site: whether it is switched on, whether its button shows on the strips, the size of its window, and where each toon's popped-out window was. Also the "Load when a game starts" and "Close when I click away" switches. **Why:** so the sites stay the way you set them.

**Turning a site off.** **Disconnect** under Settings, Sites closes the site's pages and deletes the site's folder, which signs you out. It leaves up to two empty files with the folder's name, so the closing browser cannot make the folder again; they are removed at a later start of the app. If the folder cannot be removed right away, the app removes it at its next start or before the site opens again, whichever comes first. Connecting again makes a new folder with a new id. Switching off Big Brain Town's button closes its pages and deletes its stored data in the same way.

**The browser's age.** The built-in browser is Qt WebEngine. On Windows, Linux and macOS 14.4 or later it is version 6.12, built on Chromium 140, with Qt's security fixes up to the level of Chrome 157. On macOS 12.1 to 14.3 it is version 6.9, built on Chromium 130, with security fixes up to September 2025; that version no longer receives security fixes. Use it for these three sites and, if you like, for TTR Tracker's Discord sign-in. Sign in to anything else in your normal browser.

## macOS permissions

The macOS build asks for two permissions, both under System Settings, Privacy & Security:

- **Input Monitoring**, so the app can observe the keys and clicks you make while playing, as described above.
- **Accessibility**, so the app can deliver those keys and clicks to your background game windows.

It does not request Screen Recording, Full Disk Access, or automation control of other apps.

Access to your saved accounts is gated once per launch by macOS local authentication: Touch ID where available, falling back to your Mac login password. Cancelling that prompt leaves the accounts locked, and the app does not fall back to unlocked access. If your Mac has no password, passcode, or biometrics configured at all, there is no local security boundary to honor and the vault opens without prompting.

The macOS build is ad-hoc signed and has not been notarized by Apple, which is why macOS asks you to approve it on first launch.

## Data transmitted to third parties

- **When you launch a toon.**
  - **Toontown Rewritten:** your username and password are sent to `https://www.toontownrewritten.com/api/login`. Nothing else about your machine is sent.
  - **Corporate Clash:** the app talks to four endpoints under `https://corporateclash.net/api/launcher/v1/`:
    - `register`, first-time device registration that exchanges your username and password for a launcher token. This request also sends **your computer's hostname** and, if you gave the account a label in MultiTool, **that label**, as the display name Corporate Clash shows in your account's list of authorized launchers.
    - `login`, exchanges the launcher token for a launch token
    - `metadata`, fetches launcher build metadata so versions match
    - `revoke_self`, revokes the device registration when you delete the account
  - The respective game operators' privacy policies cover that traffic.
- **When the app updates your game files.** Before each launch the app checks whether your game installation is current, and downloads any files that are missing or out of date. For Toontown Rewritten this contacts `www.toontownrewritten.com`, `cdn.toontownrewritten.com`, and the download mirror those return. For Corporate Clash it contacts `corporateclash.net` and the download server it names. These requests carry no username or password. When Corporate Clash files need repair, one request to `corporateclash.net`, which asks where to download them, carries the sign-in token for that launch; the downloads themselves do not. If the list of current files cannot be fetched, the check is skipped and the launch proceeds. If a repair has started and fails, the game is not launched.
- **When the app fetches toon portrait images.** Requests go to `https://rendition.toontownrewritten.com/render/<dna>/<pose>/<size>x<size>.png`. The transmitted values are your toon's DNA string (which encodes appearance, not identity) and the requested pose name. Responses are cached locally (see `rendition_cache/` above).
- **When the app reads live toon stats.** For Toontown Rewritten this queries `localhost` ports 1547 to 1552 (the TTR Companion API) and never leaves your machine. TTR Tracker's page, if you switch that site on, reads the same API itself and is a separate matter: see [Site pages](#site-pages). For Corporate Clash the app reads the game's own console output from a file on your disk; no request is made at all. Under Wine, keystroke forwarding uses a helper that listens on a loopback port, also never leaving your machine.
- **OS keyring services.** Passwords saved via the keyring on Linux and Windows are managed by your operating system's credential service: GNOME Keyring (Secret Service), KWallet, or Microsoft Credential Locker. Their data-handling is governed by your OS vendor's practices.
- **When a site page is switched on.** The built-in browser loads that website's live pages and whatever they load from other servers. See [Site pages](#site-pages) for when this happens and what is sent. Until you switch a site on, none of this traffic exists.
- **Update checks and update downloads.** Covered in detail in the [Update checks](#update-checks) section below.
- **No telemetry, analytics, or crash reporting.** The app does not contact any server controlled by the developer. TLS certificate verification is never disabled on any request the app makes.
- **No web tracking by the app.** ToonTown MultiTool itself sets no cookies and uses no tracking pixels, fingerprinting, or any other web-based tracking technology. A site page you have switched on is a different matter: it is that website running in a browser, so it can set cookies and do whatever else it does in any browser, under that website's privacy policy. Those cookies are kept on your machine, in `web-panels/`.
- **A note about younger players.** Toontown Rewritten and Corporate Clash are family-friendly games and may be played by children. ToonTown MultiTool does not transmit any user data to the developer, including from minors. The local-storage and login-transmission behavior described above applies equally to all users.

## How we secure your data

- **Passwords on Linux and Windows** rely on your OS-native credential store. These keep credentials encrypted at rest and unlock them only inside your authenticated user session. The app does not add its own encryption layer on these platforms; it defers to the OS security model.
- **Passwords on macOS** are encrypted by the app with AES-256-GCM, because the OS credential store is impractical for an unsigned build (see [Credentials](#credentials)). The encryption key is stored in a separate file in the same directory, readable only by your user account. Stated plainly: this protects your passwords from other user accounts on the machine, and from anyone reading a backup, a synced folder, or a stray copy of the vault file without the key beside it. It does not protect them from a program already running as you. The Touch ID gate controls access through the app, not access to the file. When the macOS build is signed with a Developer ID, the key will move into the macOS data-protection Keychain and this gap closes.
- **The configuration directory** is `0700` on Linux and macOS. That is what keeps other users on the machine out of everything in it. Inside it, `accounts.json`, the `.damaged` copies, `settings.json`, the credential vault and its key, `toon_session.json`, `arrange_state.json` and the Wine helper's record are also written `0600`. `keymaps.json`, `toon_customizations.json`, `keyring-debug.log` and the files in `rendition_cache/` are written with your system's default mode, usually `0644`, and rely on the directory. The `web-panels/` site folders are created `0700`; the files inside are written by the built-in browser. On Windows the files inherit your user's default NTFS ACLs.
- **The cache directory is not permission-restricted.** `faulthandler.log`, `inject_helper.log`, and `perf_trace.log` are written with your system's default permissions, which on most Linux and macOS systems means other users on the same machine can read them. They contain crash traces and timing data, not credentials or keystrokes. The same applies to the temporary game output captures.
- **Passwords held in memory** (when the keyring is unavailable) are never written to disk and are not used after one hour. See [Credentials](#credentials) for when they are removed.

## Your control over your data

- **Retention.** Stored data is retained until you delete it. A password held only in memory is not used after one hour.
- **Full local control.** Because all data lives on your device, you have direct access to every file. You can read or edit the JSON files in the configuration directory with any text editor, copy them between machines, or delete them at any time without contacting us.
- **Delete one account.** Remove it in the credentials editor (Launcher tab). This deletes its entry in the account list, its saved password, any launcher token, its recent toons and its place in the recent launches. Corporate Clash is asked to revoke the device registration, and the app tells you if it did not confirm that. If the password or token cannot be removed, for example because your keyring is locked, the app tells you and the account stays in the list.

  Copies of the account list are cleaned up too. The account is removed from every `accounts.json.damaged` copy, along with any entry that has no usable ID. A copy that cannot be read as an account list, or has no accounts left, is deleted. If a copy cannot be cleaned up, or the account list cannot be saved, the app tells you, and the account stays in the list without its saved login, so you can try again.

  What can stay after you delete an account:
  - **A login in a keyring that cannot be reached.** If a login may have been saved in one, the app normally asks you first. If you choose "Delete anyway", a password or launcher token saved there earlier stays, and the app cannot remove it later.
  - **An old copy in a second wallet (Linux).** The app does not remove it and does not tell you.
  - **An old Keychain item (macOS).** The app does not remove it and does not tell you. See [Credentials](#credentials).
  - **An old `credentials.enc` that cannot be decrypted (Linux).** The app tells you that the file may still contain old passwords.
  - **Pictures, looks and other copies.** Downloaded portraits, the looks you gave your toons, and the `.damaged` copies of other files stay until you delete them.
- **Sign out of a site page and delete its data.** Under Settings, Sites, use Disconnect or switch off Big Brain Town's button. You can also delete that site's folder under `web-panels/` (its name starts with the site's name) while the app is closed. See [Site pages](#site-pages).
- **Delete all saved passwords at once.** Use "Clear stored credentials" in Settings. It deletes your saved passwords and launcher tokens and asks Corporate Clash to revoke its device registrations. If something could not be removed, or may still be in a keyring that cannot be reached, the app tells you. An old copy in a second wallet on Linux, or in the Keychain on a Mac, stays without a message. Clearing does not delete the accounts: their usernames, labels and games stay in `accounts.json`, and in any `accounts.json.damaged` copy, until you delete each account.
- **Delete everything the app stores.** First delete each account in MultiTool. On Linux and Windows the saved passwords are in your operating system's credential store, and deleting files does not remove them. On a Mac, also look for old items in Keychain Access (see [Credentials](#credentials)). Then close the app and delete the configuration directory for your platform, listed in [Where your data is stored](#where-your-data-is-stored), and the diagnostics below.
- **Delete diagnostics.** Delete `~/.cache/toontown-multitool/`. Safe to remove at any time; the app recreates it on next launch. If you ever enabled the keystroke trace, delete `input-trace.log` in the settings folder as well (older versions wrote it to `/tmp`).
- **Uninstalling does not remove your configuration or cache directory.** That cleanup is your choice. The Windows uninstaller offers to remove it for you.

## Update checks

When "Check for updates at startup" is enabled in Settings, or when you click "Check now", the app reads the public releases list from `api.github.com/repos/flossbud/ToonTown-MultiTool/releases` over HTTPS. That is usually one request. There can be more: if a downloaded Windows update is waiting to be installed, the app reads that release again when it starts, even if update checks at startup are off; and when you run the app from source, the startup check can make up to four more requests to the same GitHub project to find out which commit a release was made from. No user data, machine ID, or telemetry is sent. The only identifying value is a `User-Agent` header in the form `ToonTownMultiTool/<version>`. The result is kept for six hours, and startup checks in that time use it instead of asking again, unless it says that an update is available.

If you choose to install an update, the app downloads that release's installer from GitHub's public release asset hosting. For the AppImage and the Arch packages the app opens your browser or your package manager instead of downloading anything itself.

You can disable update checks at any time in Settings, under General.

## Future features

If we add features that store more data, we will update this policy and call out the change in the release notes and changelog. We will not silently expand what the app stores or transmits.

## Changes to this policy

This policy is versioned via the project's git history. The "Last updated" date at the top changes when the policy changes. Material changes are also called out in the release notes for the version that introduces them.

## Contact

- **Privacy questions:** flossbud27@gmail.com
- **General bugs / feature requests:** [GitHub Issues](https://github.com/flossbud/ToonTown-MultiTool/issues)
