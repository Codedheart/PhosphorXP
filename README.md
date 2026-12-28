# Phosphor XP

A small always-on-top overlay for **MapleStory Classic** that shows your EXP per hour and how long until
you level. It reads the EXP numbers off your screen, the same way a screen recorder would.

<p align="center">
  <a href="docs/demo.mp4"><img src="docs/demo.gif" width="800" alt="Demo of Phosphor XP: EXP per hour, the countdown to the next 10% mark, a level-up and the compact view"></a>
  <br>
  <a href="docs/demo.mp4">Watch it in full quality</a>
</p>

## Download

1. Get **`PhosphorXP-windows.zip`** from the [latest release](../../releases/latest).
2. Right-click it and choose **Extract All…**. Keep the folder somewhere like Documents or the Desktop.
3. Double-click **`PhosphorXP.exe`**. If Windows says "Windows protected your PC", click **More info**,
   then **Run anyway**.

## First time setup

1. Run the game in **windowed** or **borderless** mode.
2. Right-click the overlay and choose **Select EXP region...**
3. Drag a box around the numbers after `EXP.` at the bottom of the game, like `68,601 [71.68%]`.

You only need to do this again if you change the game's resolution or UI size.

## At a glance

<p align="center">
  <a href="docs/infographic.png"><img src="docs/infographic.png" width="640" alt="How to read the Phosphor XP overlay, how to select the EXP region the first time, and the controls. The same information is written out on this page."></a>
</p>

## Controls

| | |
|---|---|
| Drag | Move the overlay |
| Double-click | Switch between full and compact view |
| Right-click | Goals, auto-pause, colors, opacity and everything else |
| `Ctrl+Shift+F6` | Pause or resume |
| `Ctrl+Shift+F7` | Start a new session |
| `Ctrl+Shift+F8` | Let clicks pass through to the game. Press it again to turn it off |
| `Ctrl+Shift+F9` | Compact view |

## What the numbers mean

| | |
|---|---|
| **EXP / HOUR** | Your average this session. Dying counts as a loss |
| **5M** | Your pace over the last 5 minutes |
| **% LV/H** | How much of your level you gain per hour |
| **60% IN 6:09** | Time to the next 10% mark |
| **NEXT LV** | Time to your level-up, or to your own goal |
| **LV62 @71.68%** | Your level and EXP bar. If the level is wrong, right-click > **Set level...** |

## Goals

Right-click > **Goal** to count down to something other than your next level:

- **Reach a percentage:** `75` counts down to 75%. If you're already past it, it means the next level.
- **Gain a percentage:** `15` counts down to 15% more than you have now.
- **Timer:** `1:30`, `1h30` or `45m` of training time. It stops while you're paused.

## Good to know

- **Taking breaks?** Right-click > **Auto-pause when no EXP** keeps town trips from dragging your rate down.
- **Updates** install themselves when you start the app. Your settings and history are kept.
- **Want kills, drops and mesos too?** Get [Phosphor Loot](https://github.com/Codedheart/PhosphorLoot).
