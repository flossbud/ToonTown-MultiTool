## Before you start

CI builds every package and starts it on a bare X server, a headless Wayland
compositor, Windows and macOS runners. It cannot use a real desktop, a real
keyboard or a real game. Everything below needs a person.

Quitting MultiTool never closes a game window, and no step here closes one.
Steps that clear or remove things say so: use a spare profile for those.

Start the app from a terminal so its output shows, and check these lines
first. If one is wrong, you are not running the build under test: stop.

- [ ] `[Look] toon fonts=ok theme=<light|dark> motion=<on|reduced> surfaces=shell,launcher,accounts,appearance,keysets,logs,popups,settings,update`
  (all nine surfaces; `fonts=missing:...` means the build lacks its fonts)
- [ ] `[Input] timing=wake-on-key tick=5ms release_hold=...`: `0ms` on Windows
  and macOS, `15ms unless the key reads up` on Linux. `timing=legacy` means
  `TTMT_INPUT_LEGACY_TIMING` is set: unset it.
- [ ] Settings > About shows this release's version.

## Install and update

Windows
- [ ] Fresh install with Setup: the installer opens in its own window. Turning
  Keep-Alive on shows the warning under the switch, and only "I understand,
  enable" turns it on. The app starts at the end.
- [ ] Setup over an existing v0.8.0-alpha.2 install: accounts, keysets and
  settings are kept.
- [ ] The portable zip runs from any folder.
- [ ] In-app update: on a v0.8.0-alpha.2 install, "Update ready" appears at the
  top right. "Update now" downloads, installs and brings the app back on this
  version.

Linux
- [ ] AppImage, Flatpak, .deb and the `ttmt-beta` AUR package each start with
  the whole `[Look]` line.

macOS
- [ ] The dmg installs by dragging to Applications and starts.
- [ ] With a permission missing, a "macOS Permissions" card (not a grey window)
  lists Accessibility, Input Monitoring and the Command Line Tools, each with
  Grant. A row turns granted within a second of granting it in System
  Settings. Close answers it, and it does not come back on the next start.

All platforms
- [ ] "What's new" shows once, on the first start of this version, and "Got
  it" closes it. It never covers a question card that is already up.

## First start: pick your extras

- [ ] A new profile opens on "Pick your extras": a toon with a speech bubble
  and the extras as tiles. Continue saves the choices and opens the
  launcher. It does not come back on the next start.
- [ ] Updating from an older version: "Your existing choices have not been
  touched." Only the extras that are new to you are outlined in gold.
- [ ] Switch ToonHQ or TTR Tracker on: Continue takes you to that site's
  sign-in step in the same window. The back arrow at the left of the address
  row works there.
- [ ] Switch Big Brain Town on: Continue goes straight to the launcher (it
  has no sign-in, so no step), and its button is on every Toontown Rewritten
  strip, none on a Corporate Clash one.
- [ ] Updating from a build that had ToonHQ and TTR Tracker: the screen comes
  back once, with only Big Brain Town outlined as new, switched off.
- [ ] To see it again: start once with `TTMT_EXTRAS_CHOOSER=1`
  (`TTMT_EXTRAS_CHOOSER=dry` shows it without saving anything).

## Five-minute pass

- [ ] The window is blue with a soft dotted pattern and rounded corners. The
  top band has "?", the logo on a tilted plate, the window buttons, and
  Accounts / Keysets / Settings keys.
- [ ] Pick two cards, then drag one sideways past the other: it follows the
  pointer, the other slides out of its way, and the numbers follow.
- [ ] Accounts: press a row's gear, then Done.
- [ ] Press a card's pencil: Appearance opens. Change the backdrop: the card
  changes at once.
- [ ] Keysets: press a pencil, click a key, press a keyboard key: the key cap
  shows it.
- [ ] Settings > Features: switch Keep-Alive on, answer Cancel: the switch
  stays off.
- [ ] Settings > App: switch Dark / Light with the sheet open: the whole
  window cross-fades.
- [ ] Keyboard only: Tab to Settings, Enter, Esc: the focus ring is back on
  Settings.

## Launcher

- [ ] The game keys at the top switch between Toontown Rewritten and
  Corporate Clash.
- [ ] Clicking a card picks it (blue, numbered, the toon joins the banner);
  clicking again un-picks it. Play reads "Play 1 Toon" / "Play N Toons".
- [ ] Play launches the picked toons one at a time, about two thirds of a
  second apart, in card order.
- [ ] A card's own Launch key starts only that toon. A running card shows
  "Running" and a red Stop. Stop closes that game, and a toast says
  "<name> has left the game."
- [ ] Alt + Left / Right moves the focused card. The order survives a restart.
- [ ] The star makes a toon the main toon, and the banner greets it.
- [ ] A wrong password (spare account): that card shows the reason in red and
  a "Login failed" card pops up. The rest of the party still launches.
  Several failing the same way give one card that counts the others.
- [ ] A game with no accounts: the "+" tile opens Accounts on a new account.

## Accounts, Appearance, Keysets

- [ ] Accounts: add an account, edit its sign-in in the panel under the row,
  remove one (it asks first), drag a row to reorder. The launcher's cards
  follow the same order.
- [ ] Launching an account with no saved password opens Accounts on that
  account and asks for it. Esc cancels only that account.
- [ ] ToonGuard: an account with two-step sign-in asks for the code in a card.
- [ ] Appearance: Looks, Backdrop (Auto / Solid / Gradient), Pattern, Accent,
  Pose, Framing. Every change shows at once on the card and on the toon's
  float strip. "Undo changes" puts back the look the sheet opened with, and
  Reset restores the defaults.
- [ ] Keysets: add a keyset, hide one (it is no longer offered on the strips),
  delete one, drag one to reorder (never above keyset 1). Using the same key
  twice in a set turns both key caps red.
- [ ] Keyset 1's "Detect from game" reads the game's own key settings.

## Settings

- [ ] Every page opens: Features, Hotkeys, Float strips, Sites, Games, App, Advanced,
  Logs, About.
- [ ] Hotkeys: a chord key turns blue and waits for a chord. A chord already
  in use asks "Keep it there" / "Move it here".
- [ ] In Hotkeys, choose Keysets. Record a shortcut for Next keyset and
  one for a numbered set. Focus a game and try both. Only that toon changes.
  Next skips hidden sets. Release Ctrl first and try the same shortcut again.
- [ ] In All toons, assign Start or stop all toons. Hold the shortcut for two
  seconds. The state changes once. Release it and press again to switch back.
- [ ] Assign Toggle Click Sync to the focused toon. With Click Sync enabled
  in Features, press the shortcut twice in a TTR window. The strip button
  stays visible while that toon joins and leaves the group.
- [ ] Choose Assigned only. Clear a shortcut. Its row leaves the list and
  pressing the old keys no longer triggers the action.
- [ ] Advanced > Clear stored credentials (spare profile, or be ready to type
  every password again): the accounts stay in the list and each reads "No
  password". A toon already in game keeps playing.
- [ ] Logs: lines appear live. Copy / Export / Clear each answer with a toast.
- [ ] Settings changed on any page survive a restart.

## Float strips

- [ ] Each game window gets its strip as the toon comes up, inside the window
  (on macOS, under the title bar).
- [ ] Strip size: until you pick one, it follows the screen (Small on a
  screen under 1000 high, Medium otherwise). Pick a size: it sticks after a
  restart.
- [ ] Drag a strip's corner to resize it. Drag a strip to a side of its game
  window: it turns into a column. Strip background: a shadow or a solid bar.
- [ ] Keep-Alive (stopwatch), Click Sync and ghost cursors work from the strip.
- [ ] Instant action (teal bolt): with it on, the keyset's Perform Action key
  reaches that toon as one quick tap. Holding the key sends nothing more.
- [ ] The log has `[Strips] home block on every strip; toon menu: start/stop
  only; no power button`. Every strip starts with the MultiTool emblem; each
  opens the same menu under its own strip, and only that emblem gets the
  ring. Closing toon 1's game leaves the other strips as they were.
- [ ] No strip has a green power button: the row ends with the + (or the
  site emblems). Switch a toon to passthru to leave it out, then pick a
  keyset to bring it back in.
- [ ] Right-click a portrait or name: the menu has only Stop all toons
  (Start all toons once stopped). The counters' padlock still locks them.
- [ ] Settings > Float strips > "Hide this window once toons are up": the
  window hides when the toons are up.

## Sites: ToonHQ, TTR Tracker and Big Brain Town

- [ ] The log has `[WebPanels] engine=... sites=toonhq,ttrtracker,bigbraintown`
  and `[WebPanels] window=docked=... centred size=53x58% expand popped=...`.
- [ ] Settings > Sites: Connect opens the site in its own window. The switch
  shows or hides the site's button on the strips.
- [ ] Big Brain Town's row has no Connect key, only its switch (off until you
  choose it). Its button opens the gag calculator at once, and clicking gags
  adds up damage. Expanded, all seven gag columns show.
- [ ] A site button on a strip opens the site under the strip, centred on
  it. All three buttons open it in the same place at the same size, with its
  arrow at the button pressed. It is about half the game window wide (never
  narrower than the strip) and a bit over half as tall; resize the game
  window and it follows. Pop out and Dock move it between there and its own
  window.
- [ ] Expand (the two arrows in its bar) covers the whole game window, an
  ultrawide one edge to edge. Shrink, in the same place, or Esc puts it back
  under the strip; Esc again closes it. Pop out from there opens the window
  where the small card was.
- [ ] Click into the page and type: the app keeps running.
- [ ] Back (the arrow, the mouse's Back button, Alt+Left or Cmd+[) goes to
  the page before. On the first page it is dimmed.

## Arrange game windows

Settings > Games > Game windows. Windows, Linux on X11 or XWayland, and macOS
(it needs the Accessibility permission).

- [ ] With arranging on, the game windows tile the screen as they come up,
  and the strips follow them.
- [ ] A window you move yourself stays where you put it until "Arrange now".
- [ ] Three and four game windows. A full-screen game is left alone.

## Keys in a real game

- [ ] Launch one toon and click nothing. Within about 2 s the log says
  `[Input] strict routing on: ...`. With a second toon up, both move with
  their own keysets straight away, without clicking away and back first.
- [ ] One toon up, strict keyset separation on: hold forward for 3 s. The toon
  walks smoothly and stops the moment you let go. Tap forward ten times: ten
  short steps, none that runs on.
- [ ] The same with two toons: each follows only its own keyset.
- [ ] Passthru: the log has `[Input] passthru: seats=[] ...` at start. Click
  a toon's lit keyset on its strip: no keyset is lit and the log says
  `passthru on` and `passthru: seats=[N]`. That toon no longer moves from
  another window, but in its own window it moves on its own keys at once
  (no clicking away and back), and the other toons still move with their
  keysets from there. Click any keyset to put it back. Restart the app: a
  toon left on passthru comes back on passthru.

## Keyring

Run on each desktop you can reach:

- [ ] KDE Plasma (KWallet), GNOME and Cinnamon (Secret Service), Windows
  (Credential Manager), macOS (Keychain).
- [ ] A stored password signs in. An account with no stored password asks,
  saves it, and still has it after a restart.
- [ ] A locked or missing keyring shows a one-line warning over the launcher.

## Keep-Alive stops sleep (Linux)

- [ ] Set the desktop to suspend after about 2 minutes idle. Turn Keep-Alive
  on (accept the warning). `systemd-inhibit --list --no-pager | grep
  "Keep-Alive is active"` shows one `sleep:idle ... block` row. Leave the
  machine idle past the timeout: it does not suspend.
- [ ] Turn Keep-Alive off: the row is gone. Put the power setting back.

## Theme, scale and motion

- [ ] Light, Dark and System each apply at once, on every sheet.
- [ ] Settings > App > Reduce motion: sheets, popups and cards appear without
  animation. The next start's `[Look]` line says `motion=reduced`.
- [ ] At 125 % or 150 % display scale: text is not cut off, and edges and the
  round toon pictures are crisp.

## Classic window

- [ ] `TTMT_NEXT_UI=0` starts the old window, which looks and works as in
  v0.8.0-alpha.2. Its start-up line says `[NextUI] classic window
  (TTMT_NEXT_UI=0)`.

## Exit

- [ ] Quit from the window and from the tray: the app exits cleanly, with no
  leftover processes, and the games keep running.
