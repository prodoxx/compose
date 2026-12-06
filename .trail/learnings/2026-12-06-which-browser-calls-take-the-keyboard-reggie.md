---
title: "Which browser calls take the keyboard focus on macOS when bp runs with a window, and the calls that do the same work without it"
author: Reggie
date: 2026-12-06
branch: headed-without-focus
cost: { minutes: 19, tokens: 69563 }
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
- Measured on an M4 Max with macOS 26.6, Lima 2.3.0 and Firecracker 1.18.0, with Chrome for Testing 156 for linux-arm64 on Xvfb, driven by bp on the Mac through a forwarded debug port.
- A plain Linux VM (Lima, `--vm-type=vz`) ran it well: the debug port was up in 1.3 s, `bp shot` took 0.2 s, `bp eval` and `bp snap` 0.1 s, and the frontmost app on the Mac never changed.
- bp needed no change to drive it: Lima forwards a port the guest opens on 127.0.0.1 to the same port on the Mac, and bp only talks to 127.0.0.1:$BP_PORT.
- The browser reached a server bound to the Mac's 127.0.0.1 as `http://localhost:<port>` with `--host-resolver-rules="MAP localhost 192.168.5.2"` (192.168.5.2 is the Mac as a Lima guest sees it), so the page keeps its localhost origin.

## Tried and ruled out
- `open -g -n -a <app> --args ...`: the browser still came to the front at launch.
- Leaving a tab alone with no focus emulation: in a window that is behind another app the page is hidden, and `Input.dispatchMouseEvent` got no answer (typing and screenshots still worked). This is the hang the front-tab rule in `bp/README.md` was written for.
- Moving the window off the screens with `Browser.setWindowBounds`: macOS pulled it back so its title bar stays on a screen (left -6000 became -460).
- Firecracker for this on a Mac. It needs KVM, which macOS does not have, so it runs only inside a Linux VM with nested virtualization (`limactl start --nested-virt`, M3 or newer, macOS 15 or newer). It booted, but the browser inside took 89 s and 107 s to open its debug port, `Page.captureScreenshot` got no answer in 15 s and one `bp eval` took 24 s, with 2 and with 4 vCPUs. Firecracker also has no shared folders (virtio-fs is not supported) and no GPU.
- Docker Desktop as the place to run Firecracker: its VM has no `/dev/kvm`.
- Firecracker's guide for older releases: the kernel and rootfs are no longer under `firecracker-ci/v<release>/`, they are under the newest `firecracker-ci/<YYYYMMDD>-<hash>-<n>/` prefix.

## Watch out
- Focus emulation lasts only as long as the session that set it, and every bp command is its own session. Between commands the page is hidden again (frames 0, timers once a second) unless the browser was started with `--disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-background-timer-throttling`, which Playwright also passes; with them frames and timers ran at full rate between commands.
- A tab or popup the page opens itself (a `target=_blank` link, `window.open` in a click) still brought the browser to the front, minimized window or not. No protocol call or flag prevented it in the probe.
- `alert()` did not take the focus and was answered with `Page.handleJavaScriptDialog`.
- `lsappinfo front` reads the frontmost app with no permission; `osascript` with System Events puts a permission dialog on the screen.

In the code: `bp/bin/bp.mjs` `target()` (the `Target.activateTarget` before each command), `afterClick()` (a second one), `cmds.launch` (the spawn) and `cmds.open` (`Target.createTarget` with no `background`).
- A Linux guest has no GPU on a Mac. Chrome 156 gives a page no WebGL at all there unless it is started with `--use-gl=angle --use-angle=swiftshader --enable-unsafe-swiftshader`, and then the renderer string names SwiftShader.
- What a site sees from that browser: `navigator.platform` "Linux x86_64" and a "X11; Linux x86_64" user agent (Chrome says x86_64 on arm64 too), `navigator.webdriver` false. On bot.sannysoft.com it failed one check (the SwiftShader renderer); a headless bp launch on the Mac failed three (the HeadlessChrome user agent twice, and CHR_MEMORY). No real bot-detection service was tried.
- The linux-arm64 build of the Playwright Chromium on this Mac is at `https://cdn.playwright.dev/builds/cft/<version>/linux-arm64/chrome-linux-arm64.zip`; the older `builds/chromium/<revision>/` address answers 400.
- A chroot built with `mount --rbind /sys` leaves mounts that `umount -R` reports busy; mount proc, sysfs and a plain bind of /dev instead, so a later `rm -rf` of the chroot cannot reach the VM's own /dev.
