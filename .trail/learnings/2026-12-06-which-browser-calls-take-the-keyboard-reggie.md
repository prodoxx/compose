---
title: "Which browser calls take the keyboard focus on macOS when bp runs with a window, and the calls that do the same work without it"
author: Reggie
date: 2026-12-06
branch: headed-without-focus
cost: { minutes: 193, tokens: 1515514 }
id: l-70aafec2
scope: repo
status: active
src: agent
touches:
  - jev/jev_ultrafast/browser.py
  - bp/README.md
  - bp/bin/bp.mjs
  - bp/bin/remote.mjs
  - bp/test/bp.test.mjs
  - bp/test/remote.test.mjs
  - bp/fixtures/fake-ssh.mjs
  - bin/fc_browser.py
  - bin/fc_claude.py
  - bin/fc_config.py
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
- Measured on an M4 Max with macOS 26.6.2, Lima 2.3.0, krunkit 1.3.2 and Chrome for Testing 156, driven by bp on the host.
- A macOS guest (`limactl start template:macos-26`) is the one VM where Chrome renders on the shared GPU. A page saw `ANGLE (Apple, ANGLE Metal Renderer: Apple Paravirtual device, Unspecified Version)`, WebGPU present, `navigator.platform` MacIntel and the same Mac user agent as the host. The host itself reports `... Apple M4 Max ...` in that string, so the name still tells a site it is a VM.
- That browser was ready in 3.4 s, `bp shot` took 0.1 s, bot.sannysoft.com failed nothing, and the frontmost app on the host did not change while bp drove it.
- The guest was installed and ready about 6 minutes after the command (the installer file is 18 GB and is kept in `~/Library/Caches/lima`; the VM took 26 GB).
Anything that stops a Lima VM checks for leftover processes itself and does not trust `limactl list`.
A plain `limactl stop` is tried first, and a force stop is followed by a process check.
This applies to any design where `bp` runs its browser in a Lima VM: `cmds.kill` in `bp/bin/bp.mjs` stops a browser with `pkill -f remote-debugging-port=PORT`, and a VM stop needs the same kind of process check.

In the code:
- check: `pgrep -fl 'limactl hostagent'` and `pgrep -fl '\.lima/.*/ssh\.sock'`
- stop a leftover agent: `kill <pid>`, then `kill -9 <pid>` when it is still there after 3 seconds
- the ssh mux for the VM goes away with the agent
A real second Mac on the tailnet is the one tested option that is headed, shows a real chip name, and takes no focus on the Mac the product owner works on.
`bp` stays on the working Mac and is not changed for the test: Chrome is started on the other Mac over SSH, its debug port is forwarded back, and `connect()` in `bp/bin/bp.mjs` talks to `127.0.0.1:$BP_PORT` as it always does.
A reverse forward carries the working Mac's dev server to the other Mac, so the page origin stays `http://localhost:<port>` with no Chrome flag.

Measured on a MacBook Air (Apple M5, macOS 26.6.2, Chrome for Testing 159 from Playwright's `chromium-1255`):
- debug port answered 2.0 s after the SSH spawn
- `bp clicktext`, `type`, `eval`, `shot` each took 0.7 to 0.9 s (a raw request through the forward took 0.02 s)
- `navigator.platform` MacIntel, WebGPU present, WebGL renderer `ANGLE (Apple, ANGLE Metal Renderer: Apple M5, Unspecified Version)`
- bot.sannysoft.com: 31 checks passed, 0 failed
- the frontmost app on the working Mac did not change during the run
A test helper that signals a process group (`process.kill(-pid, ...)` in Node, `kill -- -$pid` in sh) only ever signals a whole number above 1.
The guard lives at the one place that sends the signal, not at the places that collect pids, because pids reach it from many sources: a spawn result, a line a command printed, a file a test wrote by hand.
- After a bp test sent SIGKILL to every process the product owner had open (twice), the product owner's words were: "We DO NOT need those kind of destructive tests" and "u don't need to write a test for everything buddy".
- So the tests whose subject is ending processes are gone: the tests of `bp kill`, of a launch cut off half way, of a browser that is ended with its children. `bp kill` and the cleanup of a failed launch are checked by hand on the real machines.
- The tests that remain still start fake browsers and let bp's own stop scripts end them (the fake ssh runs the host's scripts on this machine). Guards on pids are promises, so the operating system enforces it: `npm test` in `bp/` starts `node --test` under `sandbox-exec` with a profile that allows a signal only to a process of the same sandbox. Each test file first proves it cannot signal the process outside (signal 0 must be refused) and exits otherwise, so `node --test` run directly refuses.
- Do not add a test that signals a process group, a negative number, or a pid taken from a file or from output without checking that process's command line first. Do not add a test just because a behaviour exists; ask whether a hand check on the real machines is the better proof.

## Tried and ruled out
- `open -g -n -a <app> --args ...`: the browser still came to the front at launch.
- Leaving a tab alone with no focus emulation: in a window that is behind another app the page is hidden, and `Input.dispatchMouseEvent` got no answer (typing and screenshots still worked). This is the hang the front-tab rule in `bp/README.md` was written for.
- Moving the window off the screens with `Browser.setWindowBounds`: macOS pulled it back so its title bar stays on a screen (left -6000 became -460).
- Firecracker for this on a Mac. It needs KVM, which macOS does not have, so it runs only inside a Linux VM with nested virtualization (`limactl start --nested-virt`, M3 or newer, macOS 15 or newer). It booted, but the browser inside took 89 s and 107 s to open its debug port, `Page.captureScreenshot` got no answer in 15 s and one `bp eval` took 24 s, with 2 and with 4 vCPUs. Firecracker also has no shared folders (virtio-fs is not supported) and no GPU.
- Docker Desktop as the place to run Firecracker: its VM has no `/dev/kvm`.
- Firecracker's guide for older releases: the kernel and rootfs are no longer under `firecracker-ci/v<release>/`, they are under the newest `firecracker-ci/<YYYYMMDD>-<hash>-<n>/` prefix.
- A Linux guest with the GPU shared (`limactl start --vm-type=krunkit template:fedora-44`, Mesa from the `slp/mesa-libkrun-vulkan` COPR). `vulkaninfo` showed `Virtio-GPU Venus (Apple M4 Max)`, but Chrome gave a page no WebGL in five setups: on Xvfb ANGLE's Vulkan backend stopped on a missing `VK_KHR_swapchain`, on a headless weston Chrome said the Wayland platform is not compatible with Vulkan, and OpenGL over Vulkan (zink) stopped on a missing `nullDescriptor` feature. That GPU path is built for compute, not for a browser's drawing.
- `sysadminctl -autologin set` in the guest: error 22. Automatic login worked by writing `/etc/kcpassword` and `autoLoginUser` in `/Library/Preferences/com.apple.loginwindow`.
- A macOS VM on the working Mac: it worked, but its WebGL renderer reads "Apple Paravirtual device", and the VM cost CPU and battery. The VMs were deleted at the product owner's request.
- Only guarding the pid (an integer above 1): it stops the one bug that happened, not the next one, and the product owner had lost trust in the suite.
- A marker variable to say "this run is sealed": anyone can set a variable. The proof is the refused signal itself.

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
- A fresh Lima macOS guest stops at the login window, and a headed Chrome needs a logged-in desktop session, so automatic login has to be set once (the password is in `~/password` in the guest; sudo asks for it except for `shutdown -h now`).
- Lima cannot turn a macOS guest's display window off, and that window came to the front on the host at each boot of the guest.
- A macOS guest gets no automatic port forwarding: `ssh -F ~/.lima/<name>/ssh.config -L 127.0.0.1:<port>:127.0.0.1:<port> lima-<name>`. The host is 192.168.5.2 from the guest, and the folders given with `--mount-only` appear at the same path.
- `open -n -a <app> --args ...` over ssh starts the browser in the guest's desktop session once that session exists.
`limactl stop --force` removes the VM's pid and socket files, so `limactl list` shows the VM as Stopped.
The `limactl hostagent` process for that VM can stay alive with no VM behind it and spin at 100% of one core.
It was seen on the `bp-fc-spike` VM (vz, nested virtualization): the agent ran for 93 minutes at 100% CPU after the force stop, until the product owner noticed the battery drain.
It ignored SIGTERM and needed SIGKILL.
- Tailscale SSH on the other Mac runs in "check" mode: a new SSH connection prints a login.tailscale.com link and waits until a person approves it in a browser, then connections pass for the check period. An unattended run needs the tailnet's SSH rule set to "accept", or an approval inside the period.
- A waiting SSH connection with `ServerAliveInterval=15` was dropped after 45 s, before the approval. Wait with `ServerAliveInterval=0`.
- Chrome becomes the frontmost app on the other Mac. The same focus calls in `target()` and `cmds.open` apply there, so a person using that Mac gets the interruptions instead.
- A plain binary spawn from an SSH session opened a headed window, because the SSH user was also the user logged in at that Mac's desktop. Not tested with the screen locked or the lid closed.
- `cmds.kill` uses a local `pkill`, so it does not stop a browser on the other Mac. `cmds.upload` passes a local path to `DOM.setFileInputFiles`, so the file has to exist on the other Mac. `--ext` builds have the same need.
- The other Mac had its own older compose and `bp`, and other debug-port browsers from other sessions. A stop must match the exact port.

In the code:
- spawn: `ssh <host> 'nohup "<Chrome for Testing binary>" --user-data-dir=/tmp/bp-air-profile-9781 --no-first-run --use-mock-keychain --password-store=basic --remote-debugging-port=9781 --window-size=1280,800 <url> &'`
- one shared connection: `ssh -o ControlMaster=auto -o ControlPath=<sock> -o ControlPersist=4h <host>`, then `ssh -o ControlPath=<sock> -O forward -L 127.0.0.1:9781:127.0.0.1:9781 <host>` and `-O forward -R 127.0.0.1:8731:127.0.0.1:8731 <host>`
- stop: `ssh <host> 'pkill -f "remote-debugging-port=9781"'`
- A placeholder pid in a fixture is never 1 or 0. Use a number no process can have (macOS pids stay below 100000).
- The same guard is in the script bp runs on the browser host (`end()` in `bp/bin/remote.mjs`): a wrong pid there would close every app on the other Mac.
- When every app on a Mac restarts in the same second and the kernel log shows no memory kill, look for a `kill -1` before anything else: `ps -Ao lstart,pid,comm` shows the shared start time.

In the code: `cleanup`, `NO_PID` and `launched` in `bp/test/remote.test.mjs`; `stopFake` in `bp/test/bp.test.mjs`; `END` in `bp/bin/remote.mjs`.
- `/bin/ps` is set-uid, and a sandbox refuses to start a set-uid program. The profile lets `/bin/ps` run outside the sandbox (`with no-sandbox`); without that line bp's stop scripts and the tests' own checks fail with "Operation not permitted".
- Chromium cannot open its own sandbox inside another one ("sandbox initialization failed"), so a test that starts a real Chromium passes `--no-sandbox`.
- A sandbox cannot be opened inside another, so bp's tests do not run inside a tool that already sandboxes its commands, and they need macOS.
- When checking bp by hand on the working Mac: every `bp launch` carries `--headless` or an explicit `BP_HOST=<the browser host>`. `COMPOSE_CONFIG` names a file, but bp reads `config.json` in that file's directory, so a test config under another file name is silently not the one bp reads, and a launch then opens a window on the working Mac.

In the code: `bp/fixtures/sealed.mjs` (`PROFILE`, `sealed`, `requireSeal`), `bp/package.json` (`test`), the first lines of `bp/test/bp.test.mjs` and `bp/test/remote.test.mjs`, `isOurs` and `cleanup` in `bp/test/remote.test.mjs`, `hostName` in `bp/bin/remote.mjs`.

## Why
`kill(-1, sig)` is not "the group of process 1": as a normal user it sends the signal to every process that user owns.
`kill(0, sig)` and `kill(-0, sig)` hit the caller's own process group, which for a test run includes the shell and the agent that started it.
In sh, `ps -o pgid= -p 1` prints 1, so "is it a group leader, then signal the group" turns pid 1 into `kill -- -1` as well, and the children of pid 1 are every app the user has open.

## What happened
On 2026-12-06 and again on 2026-12-07, every application on the product owner's Mac closed at once (Dock, Finder and all apps restarted in the same second; memory was 95% free, so it was not memory pressure).
The cause was `cleanup` in `bp/test/remote.test.mjs`: it sent SIGKILL to `-pid` for every pid in `w.pids`.
`launched()` pushes the pid found in the session file, and `writeSessionFile()` wrote a hand-made session file with `pid: 1`.
A new test called both, so cleanup ran `process.kill(-1, 'SIGKILL')`.
It also killed the agent that ran the test, twice, which looked like "the session ended" and hid the cause.
