---
title: "Which browser calls take the keyboard focus on macOS when bp runs with a window, and the calls that do the same work without it"
author: Reggie
date: 2026-12-06
branch: headed-without-focus
cost: { minutes: 1, tokens: 3058 }
id: l-70aafec2
scope: repo
status: active
src: agent
touches:
  - jev/jev_ultrafast/browser.py
  - bp/README.md
  - bp/bin/bp.mjs
---

## Decided
- Measured on macOS 26.6 with Chrome for Testing 156 (Playwright chromium-1248), the frontmost app sampled every 40 ms with `lsappinfo front`.
- A browser with a window takes the keyboard focus through three calls: starting it with a startup window, `Target.activateTarget` (bp sends it before every command that works in a tab), and `Target.createTarget` with no `background` (`bp open`).
- Each has a form that never put Chrome in front:
  - Start with `--no-startup-window`, then make the first window with `Target.createTarget {newWindow: true, background: true}` (it takes `width` and `height`).
  - Open a tab with `background: true`, or `focus: false` for a tab in front of its window's other tabs.
  - Instead of bringing a tab to the front, send `Emulation.setFocusEmulationEnabled {enabled: true}` on its session. The page then reports visible and focused, its frames run, and clicks, typing and screenshots work, also for a tab behind another tab and for a minimized window.
- jev works this way (`jev/jev_ultrafast/browser.py`: `background=True` and focus emulation), so of the two only bp takes the focus.

## Tried and ruled out
- `open -g -n -a <app> --args ...`: the browser still came to the front at launch.
- Leaving a tab alone with no focus emulation: in a window that is behind another app the page is hidden, and `Input.dispatchMouseEvent` got no answer (typing and screenshots still worked). This is the hang the front-tab rule in `bp/README.md` was written for.
- Moving the window off the screens with `Browser.setWindowBounds`: macOS pulled it back so its title bar stays on a screen (left -6000 became -460).

## Watch out
- Focus emulation lasts only as long as the session that set it, and every bp command is its own session. Between commands the page is hidden again (frames 0, timers once a second) unless the browser was started with `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-background-timer-throttling`, which Playwright also passes; with them frames and timers ran at full rate between commands.
- A tab or popup the page opens itself (a `target=_blank` link, `window.open` in a click) still brought the browser to the front, minimized window or not. No protocol call or flag prevented it in the probe.
- `alert()` did not take the focus and was answered with `Page.handleJavaScriptDialog`.
- `lsappinfo front` reads the frontmost app with no permission; `osascript` with System Events puts a permission dialog on the screen.

In the code: `bp/bin/bp.mjs` `target()` (the `Target.activateTarget` before each command), `afterClick()` (a second one), `cmds.launch` (the spawn) and `cmds.open` (`Target.createTarget` with no `background`).
