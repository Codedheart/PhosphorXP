# Phosphor XP

A small always-on-top EXP/hour overlay for **MapleStory Worlds (Artale / Classic)**, with a
CRT-terminal look and 18 color palettes. It reads the EXP numbers off your screen, the same way a
screen recorder would. For mesos per hour, use its sibling app
[Phosphor Loot](https://github.com/Codedheart/PhosphorLoot), which reads every meso pickup.

<p align="center">
  <a href="docs/demo.mp4"><img src="docs/demo.gif" width="800" alt="Demo of Phosphor XP: EXP per hour, the countdown to the next 10% mark, a level-up and the compact view"></a>
  <br>
  <a href="docs/demo.mp4">Watch it in full quality</a>
</p>

## Download (no Python needed)

**[⬇ Download the latest version](../../releases/latest)**, then grab **`PhosphorXP-windows.zip`**
under *Assets*.

1. Right-click the zip, choose **Extract All…**, then **Extract**. Don't run it from inside the zip,
   and keep the folder together: `PhosphorXP.exe` needs the `_internal` folder next to it.
2. Double-click **`PhosphorXP.exe`**. If Windows says "Windows protected your PC", click
   **More info**, then **Run anyway**. Windows shows this for small apps that aren't code-signed.
3. Run the game in **windowed or borderless** mode. Exclusive fullscreen hides overlays and can
   make screen grabs come back black.
4. Right-click the overlay and choose **Select EXP region…**. You'll see a frozen screenshot of the
   game: drag a box around the numbers after `EXP.` (for example `68,601 [71.68%]`). The status
   line confirms what it read.
The region is saved relative to the game window, so you can move the game without redoing it.
If you change the game's resolution or UI size, select it again. All settings are saved in
`%APPDATA%\PhosphorXP` and carry over to new versions.

## At a glance

<p align="center">
  <a href="docs/infographic.png"><img src="docs/infographic.png" width="640" alt="How to read the Phosphor XP overlay, how to select the EXP region the first time, and the controls. The same information is written out below."></a>
</p>

## Controls

| | |
|---|---|
| Drag | Move the overlay |
| Double-click | Switch between full and compact view |
| Right-click | Menu: pause, reset, regions, **What it sees…**, **Test level-up animation**, **Test 10% mark animation**, opacity, auto-pause, **Color palette** (18 themes, each shown in its own colors), **Check for updates** and the automatic-check toggle, the current version |
| `Ctrl+Shift+F6` | Pause / resume (EXP gained while paused isn't counted) |
| `Ctrl+Shift+F7` | Reset the session (the old one is saved to `history.csv`) |
| `Ctrl+Shift+F8` | Click-through on/off. While it's on, mouse clicks pass through to the game, so use this key to turn it off again |
| `Ctrl+Shift+F9` | Compact view |

Settings, `history.csv` and `error.log` are kept in `%APPDATA%\PhosphorXP\`. You can change the
hotkeys in `config.json`.

## What the numbers mean

- **EXP / HOUR**: net EXP gained since the session started, divided by active (unpaused) time.
  Deaths count as losses.
- **5M** (next to EXP / HOUR): EXP/hour over just the last 5 minutes.
- **60% IN 6:09** (right of the big number): time to the next 10% mark, a small target to aim for on the way to
  the level. At 55% it counts to 60%, then to 70%, and from 90% on it counts to the level-up. It
  uses your session EXP/HOUR, like **NEXT LV**. The compact view shows it as `60% 6:09`.
  When you get there, **60% REACHED!** lights up in the space just above it for a few seconds
  (in the compact view, `60% DONE!` takes the timer's place), without covering your other numbers.
- **% LV/H**: the hourly rate as a percentage of your current level.
- **NEXT LV**: time to level, based on your session EXP/HOUR. You can point it at a different
  target instead; see **Goals** below.
- **Over 1,000,000 EXP:** once you have a million EXP in a level, the HUD shows only the percentage.
  Phosphor XP keeps tracking with just the percentage: your level says how much EXP it's a
  percentage of. It reads your level from the orange **LV.** badge at the left end of the game's
  status bar with every EXP reading, so there's nothing to set up. The overlay shows the level it's
  using next to your percentage (e.g. `LV62 @71.68%`). If the badge is covered it carries on with
  the last level it knew (`LV62?` if that's only remembered from last time); you can also type it
  under right-click > **Set level…**.
- **Auto-pause when no EXP** (off by default): stops the clock after N seconds without EXP and removes the idle time past that point,
  so town trips don't drag your rate down.

### Goals

Right-click > **Goal** changes what the **NEXT LV** line counts down to:

| Goal | You enter | The line shows |
|---|---|---|
| **Next level** (default) | nothing | `NEXT LV 01:30:00`: time to finish the level |
| **Reach a percentage** | e.g. `75` | `TO 75% 00:40:00`: time until you're at 75%. If you're already past it, it means 75% of the *next* level, and the right side shows where it ends (`LV31 75%`) |
| **Gain a percentage** | e.g. `15` | `+15% 00:20:00`: time to gain 15% from where you were when you set it. It can run past 100%: +25% from 90% is the last 10% of this level plus 15% of the next |
| **Timer** | e.g. `1:30`, `1h30`, `45m` | `TIMER 01:30:00`: a plain countdown of training time |

- Percentages are per level, like the HUD, so a goal that runs into the next level uses that level's
  own EXP requirement.
- The timer counts tracked time, so it stops while you're paused (or auto-paused) and carries on
  after **Reset session**.
- When you get there the line says **GOAL REACHED!** (or **TIME'S UP!** in red) and the
  celebration plays. Pick **Next level** to go back to the default, or **Restart** to run the same
  goal again from where you are now.
- Goals are remembered when you close the app. A timer picks up with the time it had left.

### How it avoids misreads

The HUD shows EXP *within the level* plus a percentage. Each reading gives a narrow range for the
EXP your level needs (`exp ÷ pct`), and every reading on the same level has to agree with that
range. This means:

- Garbled reads are thrown out.
- Level-ups are detected without an EXP table: the gain is `(level total − old EXP) + new EXP`.
  A drop of 15+ percentage points (e.g. 98% → 0.4%) can only be a level-up, since dying costs far
  less than that, and the new reading has to fit the next level. Each level-up plays a short CRT celebration on the overlay.
- Anything unusual (a level-up, an EXP drop, a big jump, a character switch) has to show up in two
  readings in a row before it counts.
- When only the percentage is showing there's no number to check it against, so the rules are
  stricter: a level-up only counts when the level badge goes up too, other changes need three
  readings in a row, and a sudden change of more than 8% of a level is never counted
  as EXP. A lost digit (`98.82%` read as `8.82%`) can't pass for a level-up.

The reader doesn't use an OCR engine. It matches the game's own pixel font after scaling the crop
back to its native size, and it handles crisp 1:1 and smoothly scaled UI (tested at 1.0×–3.9×).

## Updates

When the downloaded app starts, it checks GitHub before it begins tracking. If there's a newer
release it installs it right away: it downloads the zip, checks it (size, SHA-256 and zip
integrity), closes, swaps in the new files and reopens with **UPDATED TO v1.x**, all before your
session begins. While it's running it only looks once an hour and never installs by itself:
the status line shows **UPDATE v1.x >**, and the update goes in next time you start the app
(or click it, then **INSTALL**). If anything goes wrong, it puts the old version back
and says **UPDATE FAILED - OLD VERSION KEPT**.

Right-click has **Check for updates**, a toggle to turn the automatic checks off, and shows the
version you're running.

Your settings, regions, level and session history are stored in `%APPDATA%\PhosphorXP`, not in
the app folder, so updates never touch them. Any other files you keep in the app folder are left
alone too.

While EXP is moving, Phosphor XP also notes your level and % once a minute in
`%APPDATA%\Phosphor\xp_samples.jsonl`. [Phosphor Loot](https://github.com/Codedheart/PhosphorLoot)
reads it to show % of a level per hour in its training history. Nothing else uses it.

The app has to be able to change its own folder, so keep the **PhosphorXP** folder somewhere you
own, like **Documents** or the **Desktop**. If it's in Program Files, or was opened straight from
inside the zip, it explains what to do and offers **DOWNLOAD MANUALLY** instead.

Running from source (`run.bat`) never installs anything. **Check for updates** just tells you
the latest version so you can `git pull`.

## Anti-cheat notes

Phosphor XP only does what screen recorders, OBS and Discord overlays do:

- **Screen grab** of two small rectangles once or twice a second (GDI BitBlt via `mss`).
- **Finding the game window** by its title, to know where those rectangles are. It uses the same
  window-list calls Alt-Tab uses.
- **Its own window**: always-on-top, no taskbar button, doesn't take focus, optional click-through,
  optionally hidden from screen capture (`SetWindowDisplayAffinity`). Hiding it from capture is
  what lets it sit on top of the HUD without blocking its own reads. It also keeps it out of
  OBS/screenshots, so turn that off in the menu if you want it on stream.
- **Global hotkeys** through `RegisterHotKey`, the same mechanism media keys and Discord push-to-talk
  use.

It never opens the game process, reads or writes game memory or files, injects DLLs, hooks
DirectX or input, or sends keystrokes or clicks. It doesn't need admin rights, so don't run it as
admin. Its only network traffic is the update check (one small request to GitHub's API at
startup and every hour) and the update download. Turn the automatic
check off in the menu if you prefer.

There's no guarantee about how Nexon treats any third-party program. Read-only screen trackers
like this are widely used, but using one is still your call under the game's terms of service.

## Development

**Run from source** (needs Python 3.10+ from python.org): double-click **`run.bat`**. The first run
sets up a `.venv`, installs the dependencies and fetches the VT323 font.

**Tests:**

```
py -3 -m pip install -r requirements.txt pytest
py -3 -m pytest tests
```

**Making a release:** the download is built on GitHub's servers by
`.github/workflows/release.yml`. Push a version tag and it builds the `.exe`, runs the tests and
publishes a Release with `PhosphorXP-windows.zip` attached. The tag is also the app's version: the
workflow writes it into `phosphor/_build_version.py` (gitignored) before building, so installed
copies know what they're running and can update themselves. Builds that aren't from a tag report
`dev` and never auto-install.

```
git tag v1.0
git push origin v1.0
```

In GitHub Desktop: **History**, right-click the commit, **Create Tag…** (e.g. `v1.0`), then
**Push origin**. To test a build without publishing, go to **Actions**, open **Build Windows
release** and click **Run workflow**. The zip appears on the run's page.

To build the same zip locally instead, double-click **`build.bat`**.

- `phosphor/reader.py`: pixel-font reader (numpy only).
- `phosphor/stats.py`: EXP bookkeeping.
- `phosphor/engine.py`: capture thread.
- `phosphor/winapi.py`: user32 helpers.
- `phosphor/ui.py`: the Tk overlay.
- `phosphor/updater.py`: self-update from GitHub Releases (stdlib only).

The reader tests use real HUD crops (see THIRD_PARTY.md).
