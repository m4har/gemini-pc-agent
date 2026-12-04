# Cross-platform capability research: macOS and Linux against the Windows baseline

Status: research complete. Input to `docs/plans/cross-platform.md`; no code changes.

## Method

Two kinds of evidence, labelled in every section:

- **Primary sources** — Apple SDK headers shipped in `MacOSX27.sdk`, Apple developer/support
  documentation, library source code on the vendor's own repository, and the freedesktop /
  systemd / kernel / Wayland specifications. Each claim names the URL and what that page proves.
- **Local probes** — executed on this machine (macOS 26.x, arm64, Python 3.15.2, venv at
  `/tmp/macv`). Results are quoted verbatim. Probes are the only thing that establishes *runtime*
  behaviour; docs alone are marked as such.

Windows behaviour is quoted from the code as it exists today, with file:line.

Nothing that would lock the screen or start the screensaver was executed.

### Parity labels

| Label | Meaning |
|---|---|
| **full** | Same capability, same UX, no user action beyond installing the tool. |
| **partial** | Real capability with a documented behavioural gap (no titles, no per-window close, no temperature sensors, …). |
| **needs-consent** | Works only after the user grants an OS-level permission (macOS TCC, Wayland portal dialog). Silent no-op or hard error before that. |
| **none** | No supported mechanism on that platform/session. |

### Verified environment

macOS 26.x, `MacOSX27.sdk`, arm64. Accessibility **not** granted (`AXIsProcessTrusted()` →
`False`), Screen Recording **not** granted (`CGPreflightScreenCaptureAccess()` → `False`), Apple
Events not authorized (`osascript … System Events` → error `-1743`). Linux was not available as a
test host — every Linux claim is documentation- or source-backed and marked accordingly.

## Capability matrix

| Capability | Windows today | macOS mechanism | Linux mechanism | Parity |
|---|---|---|---|---|
| **1. Screenshot / multi-monitor** | `ImageGrab.grab(all_screens=True)`; monitors via `EnumDisplayMonitors` (`server.py:705-719`, `766-791`) | `screencapture -x [-D n] [-R x,y,w,h] [-l winid]`; display list via `CGGetActiveDisplayList` | X11: Pillow `ImageGrab` (XCB `grabscreen_x11`) or `scrot`/`import`; displays via `xrandr` | macOS **needs-consent**; Linux X11 **full**, Wayland **needs-consent** (portal) or **none** |
| **2. Input injection** | `pyautogui` (`server.py:829-900`) | `pyautogui` → `CGEventPost(kCGHIDEventTap)` | `pyautogui` → XTEST via `python-xlib` | macOS **needs-consent** (Accessibility); X11 **full**, Wayland **none** |
| **3. Window management** | `pygetwindow` + `win._hWnd`; `snap_left/right` with `h-40` taskbar offset (`tools/window_ext.py:18-23,80-94`) | Enumerate `CGWindowListCopyWindowInfo`; focus/quit `NSRunningApplication`; move/resize/close per-window needs AX | `wmctrl` (EWMH) / `xdotool` | macOS **partial**; X11 **full**, Wayland **partial/none** |
| **4. Clipboard (text + image)** | `pyperclip`; `ImageGrab.grabclipboard()` (`tools/productivity.py:159-167`) | `pbcopy`/`pbpaste`; image via `osascript` «class PNGf» | `xclip`/`xsel` (X11), `wl-copy`/`wl-paste` (Wayland) | **full** on all three |
| **5. UI element inspection** | PowerShell + .NET `UIAutomationClient` (`tools/uia.py`) | AX API (`AXUIElementCopyAttributeValue`) | AT-SPI (`pyatspi`/GObject introspection) | macOS **needs-consent**; Linux **partial**; Windows-only depth not reachable |
| **6. Battery / prevent sleep** | `GetSystemPowerStatus`, `SetThreadExecutionState` (`tools/power_sys.py`) | `psutil.sensors_battery`; `caffeinate` / `IOPMAssertionCreateWithName` | `psutil` → `/sys/class/power_supply`; `systemd-inhibit` | **full** on both |
| **7. System metrics** | `GetSystemTimes`, `GlobalMemoryStatusEx` (`admin.py:251-306`) | `psutil` (IOKit / `host_statistics`) | `psutil` (`/proc`) | macOS **full minus temperatures**; Linux **full** |
| **8. Process / launch / open** | `tasklist`/`taskkill`, `os.startfile` (`server.py:397,424,459`) | `psutil`; `open` | `psutil`; `xdg-open`, `gio launch` | **full** on both |
| **9. Autostart** | Start Menu `.lnk` (`admin.py:345-351,1386-1414`) | `~/Library/LaunchAgents/*.plist` + `launchctl bootstrap` | `~/.config/autostart/*.desktop` (XDG) or user systemd unit | **full** on both |
| **10. Notification / volume / lock / sleep** | PowerShell toast; `keybd_event` volume keys; `LockWorkStation`; `rundll32` sleep | `osascript display notification` / `set volume`; lock **partial**; `pmset sleepnow` | `notify-send`; `pactl`/`amixer`; `loginctl lock-session`; `systemctl suspend` | macOS **partial** (lock); Linux **full** |
| **11. Shell for `run_command`** | `cmd /d /c`, `powershell.exe -ExecutionPolicy Bypass` (`server.py:280-311`) | `zsh -lc`, or `$SHELL -lc` | `$SHELL -lc` / `bash -lc` | **full** on both, PATH caveat on macOS |
| **12. Terminal/app detection, Tailscale/cloudflared** | Hardcoded `C:\Program Files\Tailscale\tailscale.exe` (`watchdog.py:46-47`) | `/Applications/Tailscale.app/Contents/MacOS/Tailscale`, `/usr/local/bin`, `/opt/homebrew/bin`; `TERM_PROGRAM` | `shutil.which`; `TERM_PROGRAM`/`TERM` | **full** on both |

---

## 1. Screenshot and multi-monitor

**Windows today.** `_list_monitors()` (`server.py:705-719`) calls `EnumDisplayMonitors` through
`wintypes.WINFUNCTYPE`; `take_screenshot` (`server.py:766-791`) calls
`ImageGrab.grab(all_screens=True)` and crops with monitor/window/region rectangles.

**macOS.** `ImageGrab.grab` on Darwin shells out to `screencapture`, not CoreGraphics:

```python
if sys.platform == "darwin":
    args = ["screencapture"]
    if window is not None:      args += ["-l", str(window)]
    elif bbox:                  args += ["-R", f"{left},{top},{right-left},{bottom-top}"]
    args += ["-x", filepath]
```
— Pillow source, [`src/PIL/ImageGrab.py`](https://github.com/python-pillow/Pillow/blob/main/src/PIL/ImageGrab.py).

`all_screens` is Windows-only in that function: on Darwin it is accepted and ignored, so the
existing `all_screens=True` call sites degrade to "primary display" without error.

`screencapture(1)` documents `-D <display>` ("1 is main, 2 secondary"), `-R x,y,width,height`,
`-l <windowid>`, `-x` (silent), `-o` (no window shadow) — so monitor-index, region and window
capture all have a native flag, matching the existing tool's three modes. Local:
`man screencapture` (macOS 26 host).

Display enumeration without Screen Recording: `CGGetActiveDisplayList` / `CGGetOnlineDisplayList`
in `CGDirectDisplay.h`, and per-display bounds via `CGDisplayBounds`.

> **The legacy image APIs are dead.** `CGWindowListCreateImage` is declared
> `SCREEN_CAPTURE_OBSOLETE(10.5, 14.4, 15.0)` and `CGDisplayCreateImage` "obsolete 15.0" in
> `CGWindow.h` / `CGDirectDisplay.h` in `MacOSX27.sdk`. The supported replacement is
> ScreenCaptureKit: `SCShareableContent` (macOS 12.3+) and `SCScreenshotManager` (macOS 14.0+),
> per those headers. This is why `mss` is not an option — its Darwin backend is built on
> `CGWindowListCreateImage`.
>
> Local anomaly worth recording: `mss` still *returned real pixels* (1680×1050) on this macOS 26
> host despite the obsoletion marking, apparently by inheriting screen-recording responsibility
> from the parent process. Obsolete ≠ removed, but it is unscheduled and must not be depended on.

**Permission.** Screen capture is gated by TCC "Screen Recording". `CGPreflightScreenCaptureAccess()`
and `CGRequestScreenCaptureAccess()` exist for exactly this (`CGWindow.h`); Apple documents the
grant in [Control access to screen and system audio recording](https://support.apple.com/guide/security/control-access-to-screen-and-system-audio-recording-sec7f8b1c93d/web).
Local probe: `CGPreflightScreenCaptureAccess()` → `False`, and
`screencapture -x /tmp/sc2.png` → non-zero exit, `could not create image from display`;
`screencapture -R 0,0,10,10` → `could not create image from rect`. It fails *loudly* here, unlike
input injection.

**Linux.** Pillow tries XCB first: `Image.core.grabscreen_x11(display_name)`; on `OSError` it falls
back through `gnome-screenshot -f`, `grim`, `spectacle -n -b -f -o` (same file). Consequences:

- X11 + `HAVE_XCB`: full-screen grab works with no external binary. `[INFERENCE]` region crop works
  because Pillow crops client-side after the full grab.
- Wayland: XCB path either fails or returns an XWayland-only view. `grim` needs the
  `wlr-screencopy` protocol, which Mutter (GNOME) does not implement — grim's own README scopes it
  to "Wayland compositors … works great with slurp and sway"
  ([grim README](https://github.com/emersion/grim)). `gnome-screenshot` is **X11-only and
  unmaintained** per its own README/Arch package notes.
- Wayland with a portal: `org.freedesktop.portal.ScreenCast` returns PipeWire streams with
  `AvailableSourceTypes` = `1 MONITOR | 2 WINDOW | 4 VIRTUAL` and per-session user consent
  ([ScreenCast portal docs](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.ScreenCast.html)).
  Capturing one frame from that stream requires a PipeWire client — a new dependency, not a flag.

**Multi-monitor on Linux.** `xrandr --listmonitors` / `--listactivemonitors` (`xrandr(1)`) gives
per-output geometry under X11. Under Wayland there is no equivalent outside the portal.

**Verdict.** macOS **needs-consent** (mechanism complete, blocked on TCC — and the tool must
distinguish "no permission" from "no display" instead of reporting a generic failure). Linux X11
**full**; Wayland **needs-consent** if the portal is used, **none** with the current X11-only
decision in the plan.

---

## 2. Input injection (mouse, keyboard, drag, scroll)

**Windows today.** `pyautogui` for move/click/drag/scroll (`server.py:829-900`); `type_text`
(`server.py:939-996`) pastes via `hotkey("ctrl","v")` at `server.py:956`; `press_key` uses pyautogui
key names.

**macOS.** pyautogui's Quartz backend is
[`pyautogui/_pyautogui_osx.py`](https://github.com/asweigart/pyautogui/blob/master/pyautogui/_pyautogui_osx.py):
mouse/keyboard events are posted with `CGEventPost(kCGHIDEventTap, event)` and cursor position is
set with `CGWarpMouseCursorPosition`. `_size()` reads `CGDisplayPixelsWide/High`.

**Permission — the decisive detail.** `CGEvent.h` (in `MacOSX27.sdk`) states that key events are
delivered only when the process is trusted for accessibility; accessibility trust is queried with
`AXIsProcessTrustedWithOptions` and requested with `kAXTrustedCheckOptionPrompt`
(`AXUIElement.h:55-74`). Local probe: with `AXIsProcessTrusted()` → `False`,
`CGEventPost` mouse moves were a **silent no-op** — no exception, no movement — while
`CGWarpMouseCursorPosition` still moved the cursor (it bypasses the event tap).

That asymmetry dictates the design: **check `AXIsProcessTrustedWithOptions` before injecting and
return `needs-consent` with the System Settings path**, because a silent no-op is
indistinguishable from "the click missed" and will burn the model's retries. Apple's user-facing
page: [Control access to accessibility features](https://support.apple.com/guide/security/control-access-to-accessibility-features-sec7f8b1c93d/web).

**The Retina coordinate trap.** Local probe on this host:

| API | Value |
|---|---|
| `CGDisplayPixelsWide/High` (what pyautogui's `size()` returns) | 1680 × 1050 |
| `CGDisplayModeGetPixelWidth/Height` (real framebuffer) | 3360 × 2100 |
| `backingScaleFactor` | 2.0 |

pyautogui and `CGEventPost` work in **points**; `screencapture` and ScreenCaptureKit produce
**backing pixels**. So a bbox computed from a screenshot must be divided by
`backingScaleFactor` before it is fed to `mouse_click`. On Windows this class of bug cannot occur.
This is the single most likely source of "clicks land in the wrong place" reports after a naive
port.

**`type_text` shortcut.** `server.py:956` hardcodes `ctrl+v`. On macOS the paste shortcut is
`Command+V`; unchanged, `type_text(use_clipboard=True)` would paste nothing (or trigger a different
action) in every app. pyautogui's macOS backend maps `'command'` to the Command key. One-line fix,
but it is a behavioural break, not a style issue.

**Linux X11.** pyautogui's X11 backend is
[`_pyautogui_x11.py`](https://github.com/asweigart/pyautogui/blob/master/pyautogui/_pyautogui_x11.py);
it injects through XTEST (`Xlib.ext.xtest.fake_input`). The XTEST extension specification
([XTEST protocol](https://www.x.org/releases/X11R7.7/doc/xextproto/xtest.html)) defines synthetic
device events at the server level — full parity, including absolute `XTestFakeMotionEvent`.

Caveat already known from the plan: that module evaluates `Display(os.environ['DISPLAY'])` **at
import**, so `import pyautogui` raises `KeyError: 'DISPLAY'` on a headless host and on a
Wayland-only session. Must be a lazy import.

**Linux Wayland.** No sanctioned absolute-pointer or keyboard injection for a normal client:

- `wl_pointer` motion is surface-local and relative; there is no "warp to global (x,y)" request in
  `wayland.xml`.
- `xdotool(1)` states it is "a command-line X11 automation tool" using "X11's XTEST extension" —
  it reaches only XWayland clients and cannot move the real cursor outside an X11 surface.
- `wtype` needs the `virtual-keyboard` protocol, which is compositor-specific and absent from
  GNOME/KDE `[UNVERIFIED]` for the current compositor versions.
- `ydotool` needs `/dev/uinput` write access (root or udev rule) — a system privilege the agent does
  not have.
- The supported path is the **RemoteDesktop portal**
  ([docs](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html)):
  `NotifyPointerMotionAbsolute`, `NotifyPointerButton`, `NotifyKeyboardKeycode`, with a user consent
  dialog per session and persist/restore tokens. That is **needs-consent** and a substantial new
  dependency (D-Bus + PipeWire), which the plan explicitly rules out.

**Verdict.** macOS **needs-consent**. Linux X11 **full** with `cmd`→`ctrl` and DISPLAY-lazy-import
fixes. Wayland **none** under the plan's X11-only decision.

---

## 3. Window management (list, focus, close, move, resize, snap)

**Windows today.** `pygetwindow` with `win._hWnd` exposed in output (`server.py:1028-1083`);
`tools/window_ext.py:80-94` implements `snap_left/snap_right` by computing `h-40` for the taskbar.

**macOS — three tiers, and only the first is free.**

1. *Enumerate*: `CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID)`
   returns per-window dictionaries with `kCGWindowOwnerName`, `kCGWindowBounds`,
   `kCGWindowLayer`, `kCGWindowNumber`. Local probe: 26 on-screen windows, **2 with a name**.
   `kCGWindowName` is documented in `CGWindow.h` as "If present" — it is omitted unless the caller
   holds Screen Recording. So a window list is available without consent but **titles are not**,
   and every tool here is title-driven (`list_windows(title_filter=…)`, `focus_window(...)`).
2. *Focus / quit*: `NSRunningApplication` — `activateWithOptions_(NSApplicationActivateIgnoringOtherApps)`
   and `terminate()` (`NSRunningApplication.h:148`) need **no** TCC grant. `NSWorkspace.runningApplications()`
   and `frontmostApplication()` worked in the local probe.
3. *Per-window close / move / resize*: requires the AX API —
   `AXUIElementCopyAttributeValue` for `kAXWindowsAttribute`, `AXUIElementSetAttributeValue` for
   `kAXPositionAttribute`/`kAXSizeAttribute`, and the `AXCloseButton` press. Local probe without
   consent: `AXUIElementCopyAttributeValue` → error **-25211**, which `AXError.h` defines as
   `kAXErrorAPIDisabled`. So tier 3 is **needs-consent**, and when consent is absent the error code
   is unambiguous — surface it.

There is no macOS window "snap" API at all. `NSWindow` tiling is an app-side / System Settings
feature; a cross-app snap must be implemented as a move+resize via AX (tier 3). The `h-40` taskbar
offset is meaningless on macOS (menu bar is 24–37 pt and the Dock floats), so `window_ext` needs a
per-OS inset, not a ported constant.

**Linux X11.** `wmctrl` is the right primitive: it is "a command that can be used to interact with an
X Window manager that is compatible with the EWMH/NetWM specification" and can "request that certain
window management actions be taken" (`wmctrl(1)`) — that covers list, activate, close, and
`-e` geometry moves. `xdotool` covers the rest via Xlib. Both are full parity under X11; `wmctrl`
additionally gives real title strings without any consent model.

**Linux Wayland.** `ext-foreign-toplevel-list-v1` can **list** toplevels and handle
`closed`/`done`, but its only input requests are `stop`/`destroy` — there is no activate, move,
resize or close
([wayland-protocols staging](https://gitlab.freedesktop.org/wayland/wayland-protocols/-/blob/main/staging/ext-foreign-toplevel-list/ext-foreign-toplevel-list-v1.xml)).
Activation/close go through `xdg-desktop-portal` (`org.freedesktop.portal.RemoteDesktop` or the
newer `GlobalShortcuts`/`Activation` paths), i.e. consent + new dependency. Verdict **none** under
the plan.

**Verdict.** macOS **partial** (enumerate without titles, focus/quit full, move/resize/close
needs-consent). Linux X11 **full**, Wayland **none**.

---

## 4. Clipboard, text and images

**Windows today.** `pyperclip` for text (`server.py:997-1012`); `clipboard_image()` uses
`ImageGrab.grabclipboard()` and rejects the file-list case explicitly
(`tools/productivity.py:159-167`). `record_clipboard_entry` keeps a history.

**macOS text.** pyperclip's Darwin backend shells to `pbcopy`/`pbpaste`, with an AppKit
`NSPasteboard` fallback when those are missing
([pyperclip source](https://github.com/asweigart/pyperclip/blob/master/src/pyperclip/__init__.py)).
Zero work. Local probe: `pyperclip.copy`/`paste` roundtrip OK.

**macOS images — this is a genuinely free win.** Pillow's `grabclipboard()` on Darwin runs
`osascript` and decodes the «class PNGf» flavour rather than using CGImage. Local probe: wrote a
16×12 PNG, loaded it into the pasteboard with
`osascript -e 'set the clipboard to (read (POSIX file "…") as «class PNGf»)'`, then
`ImageGrab.grabclipboard()` returned a 16×12 image with the correct pixel — **no TCC prompt**.
The pasteboard is a per-user service; reading image data from it is not a TCC-gated resource. So
`clipboard_image()` keeps its existing body verbatim; only its error string ("Windows clipboard")
needs rewording.

**macOS caveat for `type_text`.** Pasting through `cmd+v` writes/reads the same pasteboard the user
is using. The Windows code already accepts that trade; document it, do not fight it.

**Linux.** pyperclip selects `xclip`/`xsel` on X11 and `wl-copy`/`wl-paste` on Wayland
(same file). `wl-copy`/`wl-paste` (`wl-clipboard`) is the canonical Wayland CLI; `wl-paste --type
image/png` reads an image. `wl-copy` forks a process that must stay alive to own the selection —
a real operational detail ([wl-copy(1)](https://github.com/bugaevc/wl-clipboard), local man page).
Pillow's Linux `grabclipboard()` tries `wl-paste -t image` then `xclip -t image/png` and otherwise
raises `NotImplementedError`, per the same `ImageGrab.py` source.

Under the plan's X11-only decision, `xclip` is the dependency; `wl-clipboard` is only needed if
Wayland clipboard is adopted later.

**Verdict.** **full** on all three platforms, images included. This is the one area where the
port is mechanical.

---

## 5. UI element inspection

**Windows today.** `tools/uia.py` embeds a PowerShell script that loads .NET
`UIAutomationClient`/`UIAutomationTypes`, walks the automation tree from the desktop root, and
returns element names/control types/bounding rectangles; `click_element` then clicks a matched
element's centre. Depth here is genuinely Windows-best-in-class: any app exposing MSAA/UIA is
inspectable.

**macOS.** The equivalent is the AX (Accessibility) API: `AXUIElementCreateApplication(pid)`,
`AXUIElementCopyAttributeValue` over `kAXChildrenAttribute`, `AXUIElementCopyActionNames`, and
`AXUIElementPerformAction` (`AXUIElement.h`, `AXError.h` in `MacOSX27.sdk`). Apple's grant page:
[Control access to accessibility features](https://support.apple.com/guide/security/control-access-to-accessibility-features-sec7f8b1c93d/web).
`AXIsProcessTrustedWithOptions(kAXTrustedCheckOptionPrompt)` is the request path; without it every
call returns `kAXErrorAPIDisabled` (-25211), verified locally.

Two structural differences from UIA:

- There is no "walk from the desktop root" entry point that enumerates all apps' trees in one call;
  you enumerate `NSWorkspace.runningApplications()` (or `CGWindowListCopyWindowInfo` owners), then
  create one `AXUIElement` per PID and walk that.
- Apps that opt out of accessibility (some Electron/Java apps, and anything not
  `AXManualAccessibility`-enabled) expose a shallow tree. Electron documents the same problem and
  its own workaround is a Chromium flag (`--force-renderer-accessibility`), i.e. an app-side opt-in
  the agent cannot force.

Coverage is therefore **needs-consent and narrower than UIA**. Enough to locate buttons in native
AppKit apps; not enough to guarantee parity. The plan already classifies this as
best-effort/out-of-scope, which the evidence supports.

**Linux.** AT-SPI2 is the accessibility bus: `at-spi2-core` ships the `Atspi-2.0` typelib and the
GObject override `gi/overrides/Atspi.py`, so the client side is `gi.repository.Atspi` via PyGObject.
`pyatspi` itself is **not on PyPI** (404 at `pypi.org/project/pyatspi/`) — it is packaged by distros
(`python3-pyatspi` on Debian/Ubuntu, `python-atspi` on Arch). A pip-only install cannot depend on it.

Two operational gates:

- The toolkit must have accessibility enabled. GTK4 exposes it through `GTK_A11Y` (backend
  selection) and GNOME through `org.gnome.desktop.interface toolkit-accessibility`; without that,
  GTK apps publish little or nothing on the bus.
- Apps must be built with ATK/AT-SPI support. Chromium/Electron again need
  `--force-renderer-accessibility`.

Coverage is **partial**: good on GTK/Qt-with-plugins, absent on many others, and the bus is
display-server independent (works on Wayland, unlike everything else in this document — worth
noting because it is the one GUI capability that survives a Wayland session).

**Verdict.** macOS **needs-consent** (and shallower). Linux **partial**. No parity with UIA depth on
either; `click_element` can be implemented on macOS via AX `AXPress`/position, on Linux via
AT-SPI `Action.do_action(0)` — both behind capability checks.

---

## 6. Battery and sleep prevention

**Windows today.** `tools/power_sys.py` calls `SetThreadExecutionState(ES_CONTINUOUS |
ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)` for `prevent_sleep`, and `GetSystemPowerStatus` into a
`SYSTEM_POWER_STATUS` struct for `get_battery_info`.

**Battery.** `psutil.sensors_battery()` is implemented per platform:
`_psosx.py` uses IOKit `IOPSCopyPowerSourcesInfo`; `_pslinux.py` reads
`/sys/class/power_supply/*/{capacity,status,power_now,energy_now}`. Both return
`sbattery(percent, secsleft, power_plugged)` with the same shape. Local probe on macOS:
`pmset -g batt` → `52%; discharging; 5:52 remaining`, matching what psutil reports. The kernel's
`Documentation/ABI/testing/sysfs-class-power` defines `CAPACITY`/`STATUS` as the required
attributes, so the Linux path is spec-backed rather than distro-luck.

No battery (desktop, VM): `sensors_battery()` returns `None` — must be a value, not an exception.

**Sleep prevention, macOS — two mechanisms, both unprivileged.**

- `caffeinate` (local `man caffeinate`): `-d` prevent display sleep, `-i` prevent idle system
  sleep, `-s` prevent system sleep (**AC power only**), `-u` declare user activity, `-t <seconds>`
  timeout, and `caffeinate -i <cmd>` holds the assertion for the child's lifetime. The
  "utility invoked" note means `-t` only applies when caffeinate itself is the long-lived process —
  which it is, launched as a background job.
- `IOPMAssertionCreateWithName(kIOPMAssertionTypeNoDisplaySleep, …)` from
  `IOKit/pwr_mgt/IOPMLib.h`, whose header states no special privileges are required. Local probe:
  `IOPMAssertionCreateWithName` rc = `0`, id = 33726, `IOPMAssertionRelease` rc = `0`; and
  `pmset -g assertions` listed `PreventUserIdleDisplaySleep 1`. This is the better primitive: no
  subprocess, and the assertion is tied to the process so it cannot leak.

Mapping `keep_display_on`: true → `kIOPMAssertionTypeNoDisplaySleep`; false →
`kIOPMAssertionTypeNoIdleSleep`. `SetThreadExecutionState` maps 1:1.

**Sleep prevention, Linux.** `systemd-inhibit(1)` takes `--what=` with values including `idle`,
`sleep`, `shutdown`, `handle-lid-switch`; the lock is tied to the invoking process's lifetime unless
`--mode=block` is chosen. `systemd-inhibit --what=idle:sleep --who=… --why=… sleep infinity` run as a
supervised child is the direct analogue. Non-systemd distros (Alpine, Void without systemd) have no
equivalent `[UNVERIFIED]` — no portable fallback short of an X11 `xset s off` hack, which only
covers the X screen saver.

**Verdict.** Battery **full** on both via `psutil`. Sleep prevention **full** on both
(`caffeinate`/IOKit assertion; `systemd-inhibit`).

---

## 7. System metrics (CPU, memory, disk, uptime)

**Windows today.** `admin.py:251-306` calls `GetSystemTimes` (idle/kernel/user deltas),
`GlobalMemoryStatusEx` (`MEMORYSTATUSEX`), and `disk_usage` over `C:\ D:\ E:\`.

**Both POSIX platforms.** `psutil` covers all of it with one code path:

| Metric | psutil call | Backing implementation |
|---|---|---|
| CPU % | `cpu_percent(interval=…)` | macOS `host_statistics(HOST_CPU_LOAD_INFO)`; Linux `/proc/stat` |
| Per-core | `cpu_percent(percpu=True)` | same |
| Memory | `virtual_memory()` | macOS `host_statistics64(HOST_VM_INFO64)` + `sysctl`; Linux `/proc/meminfo` |
| Swap | `swap_memory()` | macOS `sysctl vm.swapusage`; Linux `/proc/meminfo` |
| Load | `getloadavg()` | macOS `getloadavg(3)`; Linux `/proc/loadavg` |
| Uptime | `boot_time()` | macOS `sysctl kern.boottime`; Linux `/proc/stat btime` |
| Disk usage | `disk_usage(path)` | `statvfs(3)` on both |
| Disk list | `disk_partitions()` | macOS `getmntinfo(3)`; Linux `/proc/self/mounts` |
| Net counters | `net_io_counters()`, `net_if_stats()` | `getifaddrs(3)` both |

Verified locally on macOS for `cpu_freq`, `getloadavg`, `swap_memory`, `disk_partitions`,
`net_if_stats`, `process_iter`, `children`, `wait_procs` — all returned real values.

**The one gap: temperatures and fans.** `psutil.sensors_temperatures()` and `sensors_fans()` are
Linux-only in practice — the Linux backend reads `hwmon` sysfs; the macOS backend has no
implementation (Apple exposes SMC through a private IOKit `AppleSMC` interface, documented nowhere
by Apple). So a metrics panel with a temperature tile shows `UNAVAILABLE` on macOS, and reading it
would require private API `[UNVERIFIED]` — do not attempt.

**Disk roots.** `C:\ D:\ E:\` must become: macOS `/` plus `/Volumes/*`; Linux `/` plus mounts from
`disk_partitions()` filtered to real filesystems. Filtering matters — `/proc`, `/sys`, `/dev`,
`/run` and loop/squashfs mounts pollute the list and inflate "disk" totals.

**`disk_usage("C:\\")`** (`server.py:369`) hard-fails on POSIX; use `"/"` plus the platform's mount
roots.

**Verdict.** **full** on both, minus temperature/fan sensors on macOS (**partial** for any panel
that expects them).

---

## 8. Processes, launching, opening

**Windows today.** `list_processes` parses `tasklist /FO CSV /NH` (`server.py:397`);
`kill_process` runs `taskkill /PID <pid> /T /F` (`server.py:424`); `open_application` uses
`os.startfile(target)` or `Popen(..., creationflags=CREATE_NEW_CONSOLE)` (`server.py:441-463`).

**Processes.** `psutil.process_iter(['pid','name','username','cpu_percent','memory_info'])` returns
the same fields on both platforms; `p.name()`, `p.pid`, `p.username()`. Output formatting changes
from CSV rows to a table the tool builds — the tool contract (`str`) is unaffected.

**Kill, including tree-kill.** `taskkill /T` walks the child tree. `psutil` gives `p.children(recursive=True)`;
terminate children first, then the parent, then `wait_procs(timeout=…)`, then `kill()` on survivors.
This reproduces `/T /F` semantics and is more controllable than `/F` alone. Note macOS: `SIGTERM`
is often ignored by GUI apps; `kill()` (SIGKILL) is the equivalent of `/F`.

**`os.startfile`.** Windows-only, and it is the whole of the no-arguments path. Substitutes:

- macOS: `open <target>` (`open(1)`): resolves app bundles by name, opens documents with the
  default handler, and opens URLs. `open -a <App>` for a specific app. Local probe: `/usr/bin/open`
  present and documented.
- Linux: `xdg-open <target>` (`xdg-open(1)`) for files/URLs, resolved through the desktop
  environment's MIME associations; `gio launch <desktop-file>` for a `.desktop` file specifically
  (`gio(1)` / GIO docs). `xdg-open` is the closer analogue of `os.startfile`.

The `arguments` branch (`Popen(argv, …)`) is already POSIX-correct **except**
`shlex.split(arguments, posix=False)` at `server.py:451`, which applies Windows quoting rules.
`posix=True` on POSIX. `CREATE_NEW_CONSOLE` → `start_new_session=True` if a detached console is
wanted, otherwise drop it.

**Verdict.** **full** on both.

---

## 9. Autostart at login

**Windows today.** `admin.py:345-351` probes the Start Menu Startup folder for a `.lnk`;
`admin.py:1386-1414` toggles it by spawning `powershell.exe -File install-autostart.ps1`, which
creates the shortcut through `WScript.Shell` COM.

**macOS — LaunchAgent.** A plist at `~/Library/LaunchAgents/<label>.plist` with `Label`,
`ProgramArguments`, `RunAtLoad`, `KeepAlive` (`launchd.plist(5)`). Enable/disable with
`launchctl bootstrap gui/$UID <plist>` / `launchctl bootout gui/$UID/<label>`; query with
`launchctl print gui/$UID/<label>` (non-zero exit when absent). Local probe: `launchctl bootstrap
gui/$UID` returned `0`, and `launchctl print` correctly reported loaded vs absent. So the
"is autostart installed?" probe the dashboard needs is a `launchctl print` exit code, and the toggle
is bootstrap/bootout — no COM, no GUI scripting.

Two traps:

- **PATH.** Local probe: a LaunchAgent-launched process saw
  `PATH=/usr/bin:/bin:/usr/sbin:/sbin`, while `zsh -lc` in a terminal gave the full Homebrew PATH.
  Anything resolved with `shutil.which` at startup (tailscale, cloudflared, python) will be missing
  under launchd. Either write an explicit `EnvironmentVariables`/`PATH` into the plist or resolve
  binaries through a login shell. This affects area 12 directly.
- **Notification/automation identity.** A LaunchAgent is not a user app; `osascript` run from it may
  be attributed differently for Automation consent. `[UNVERIFIED]` — no way to test without
  granting TCC.

`SMAppService` (macOS 13+) is the modern, supported way to register a login item from a signed app
bundle; it does not apply here because the server runs from a venv script, not a bundle.

**Linux — two options, pick one.**

- **XDG autostart**: a `.desktop` file in `$XDG_CONFIG_HOME/autostart` (default
  `~/.config/autostart`) — the Desktop Application Autostart Specification. Keys used by the
  dashboard: `Type=Application`, `Exec=`, `Hidden=true` to suppress, `OnlyShowIn=`/`NotShowIn=` to
  restrict to a desktop, `X-GNOME-Autostart-enabled=` (GNOME extension). Toggle = write/delete the
  file. This is per-desktop-session and needs a desktop that implements the spec (GNOME, KDE,
  XFCE do).
- **systemd user unit**: `~/.config/systemd/user/<name>.service` plus
  `systemctl --user enable --now <name>`; `systemctl is-enabled <name>` returns the state and a
  non-zero exit for disabled/absent (`systemctl(1)`). To bind it to a graphical session,
  `WantedBy=graphical-session.target` with `PartOf=graphical-session.target`, per `systemd.special(7)`:
  "This target is active whenever any graphical session is running" (added in v234).

Recommendation: XDG autostart as the default (matches the Windows "Startup folder" mental model and
needs no systemd), systemd unit as the alternative for headless/systemd hosts.

**Verdict.** **full** on both.

---

## 10. Notifications, volume, lock, sleep

Four small capabilities with very different portability. Grouped because they share the
"one subprocess call" shape in `tools/power_sys.py` / `tools/productivity.py`.

### 10a. Notifications — full on both

**Windows today.** `send_windows_toast` (`tools/productivity.py:57-80`) builds a PowerShell
`ToastNotificationManager` script with `ToastText02` template and shows it under the app id
"Gemini PC Agent".

**macOS.** `osascript -e 'display notification "msg" with title "t" subtitle "s" sound name "x"'`.
`display notification` is a StandardAdditions command — the verb is defined in
`/System/Library/ScriptingAdditions/StandardAdditions.osax/Contents/Resources/StandardAdditions.sdef`
on any macOS install. Local probe: `osascript -e 'display notification …'` returned rc = 0, banner
posted.

Caveats to document: the notification is attributed to whatever app owns the `osascript` process
(typically Script Editor / the host terminal), the user can silence that app in Notification
Settings, and there is no "replace/update an existing notification by id" or action-button support
through this verb. `[UNVERIFIED]` whether a LaunchAgent-launched `osascript` prompts for Automation
consent on first use — plausible, untestable here without granting TCC. The supported API is
`UNUserNotificationCenter` (requires a signed bundle and a delegate run loop) — not applicable to a
CLI server.

**Linux.** `notify-send` speaks `org.freedesktop.Notifications` over D-Bus; the spec
([Desktop Notifications Specification](https://specifications.freedesktop.org/notification-spec/latest/))
defines `Notify(app_name, replaces_id, icon, summary, body, actions, hints, expire_timeout)` and it
is the same interface `notify-send(1)` calls. `replaces_id` gives update-in-place, which is *better*
than both Windows and macOS here. Needs a notification daemon on the session bus; absent in a bare
TTY/SSH session (returns a D-Bus error).

### 10b. Volume — full on both

**Windows today.** `set_volume` presses media keys through `keybd_event` (VK_VOLUME_UP/DOWN/MUTE)
in `tools/power_sys.py`.

**macOS.** `osascript -e 'set volume output volume 40'` and
`-e 'output volume of (get volume settings)'`; `set volume output muted true`. Local probe: both
read and write returned rc = 0 and the value changed. `[UNVERIFIED]`: whether absolute set requires
no permission at all on all macOS versions — it worked here without TCC.

**Linux.** `pactl set-sink-volume @DEFAULT_SINK@ 40%`, `pactl set-sink-mute @DEFAULT_SINK@ toggle`
(PulseAudio/PipeWire `pactl`), with `amixer -D pulse sset Master 5%+` as the ALSA fallback
(`amixer(1)`). Reading: `pactl get-sink-volume @DEFAULT_SINK@`. Works under both X11 and Wayland
because it talks to the sound server, not the display server — one of the few capabilities
unaffected by Wayland.

### 10c. Screen lock — macOS partial, Linux full

**Windows today.** `lock_screen()` → `LockWorkStation()` from `user32`.

**macOS: no supported mechanism.** The historical path was
`/System/Library/CoreServices/Menu Extras/User.menu/Contents/Resources/CGSession -suspend`. Local
probe: **no `CGSession` binary exists on macOS 26**. The private `login.framework` still exists in
`/System/Library/PrivateFrameworks/`, but its `login` symlink currently dangles
(`Versions/Current/login` → `Versions/A/login`, target absent), so `SACLockScreenImmediate` is not
loadable — confirmed by `ctypes.CDLL` failing on the realpath. Depending on a private, absent
symbol is not viable.

What remains:

1. Synthesize ⌃⌘Q (Lock Screen) with `CGEventPost` — requires Accessibility, i.e. **needs-consent**,
   and it relies on a system key equivalent the user can rebind.
2. `pmset displaysleepnow` (`pmset(1)`: "pmset [touch | sleepnow | displaysleepnow | boot]") turns
   the display off. It locks **only** if "Require password immediately after sleep or screen saver
   begins" is set. Local probe: `defaults read com.apple.screensaver askForPassword` → unset, so on
   this host it would blank the screen without locking. Also note the man page: "pmset must be run
   as root in order to modify any settings" — but `sleepnow`/`displaysleepnow` are actions, not
   settings, and ran unprivileged in the probe.
3. `open -a ScreenSaverEngine` starts the screen saver; it locks only with the same
   "require password" setting. Local probe confirmed the bundle exists
   (`/System/Library/CoreServices/ScreenSaverEngine.app`); it was **not** launched, because that
   would take over the tester's session.

Additionally `sysadminctl -screenLock status` reports the lock policy — usable to *tell the user why*
the lock did not lock, which is the difference between a confusing tool and a correct one.

**Verdict on macOS: partial.** Implemented as display-off plus a policy check, documented honestly;
the ⌃⌘Q variant is available only when Accessibility is already granted for input injection (it is
the same grant, so it is free to add).

**Linux.** `loginctl lock-session` (added in systemd v233) asks the session's lock handler to lock;
GNOME/KDE/sway all implement it. `systemctl suspend` suspends. Both are unprivileged for the owning
user. If no lock handler is registered the call succeeds silently without locking — same honesty
problem as macOS `displaysleepnow`, so `loginctl show-session` should be consulted.

### 10d. Sleep / suspend — full on both

macOS `pmset sleepnow`; Linux `systemctl suspend`. Both unprivileged. `[INFERENCE]` `pmset sleepnow`
puts the machine to sleep immediately; the man page lists it as an action without a permission
requirement, matching the successful unprivileged `displaysleepnow` behaviour observed.

**Verdict for area 10.** macOS **partial** (three of four full, lock degraded); Linux **full**.

---

## 11. Shell for `run_command`

**Windows today.** `run_command` (`server.py:270-340`) takes `shell: "cmd" | "powershell"`, builds
`cmd /d /c <line>` or `powershell.exe -NoProfile -ExecutionPolicy Bypass -Command <line>`, and
passes `creationflags=CREATE_NO_WINDOW`. `config.py:54-64` denylists `C:\Windows\System32`,
`C:\Program Files`, `C:\Program Files (x86)`.

**macOS and Linux are the same shape**: a login shell running `-lc`.

- `$SHELL -lc '<line>'` — POSIX. `-l` makes it a login shell so `/etc/profile`, `~/.profile`,
  `~/.zprofile`/`~/.zshrc`-adjacent startup files run and the user's real PATH is present.
- macOS default `$SHELL` is `/bin/zsh` since Catalina; `bash -lc` and `sh -lc` must also be accepted
  because the tool exposes a `shell` parameter.

**Why `-l` is not optional — measured.** Local probe:

| Context | PATH |
|---|---|
| LaunchAgent-spawned process (inherits launchd env) | `/usr/bin:/bin:/usr/sbin:/sbin` |
| `zsh -lc 'echo $PATH'` | full shell PATH including `/opt/homebrew/bin` |

Without `-l`, `run_command`'s `git`, `node`, `brew`, `cloudflared` all become "command not found"
under autostart, while working perfectly when the agent is started from a terminal. This is the
classic macOS agent bug; `-lc` is the fix and it must apply to the server's own binary lookups too
(area 12).

**Environment differences to expect:**

- No `USERNAME`, no `SESSIONNAME`, no `APPDATA`/`LOCALAPPDATA`/`ProgramFiles`. Use `USER`/`LOGNAME`,
  `HOME`, `XDG_CONFIG_HOME`/`XDG_DATA_HOME` (with `~/.config` / `~/.local/share` defaults per the
  [XDG Base Directory spec](https://specifications.freedesktop.org/basedir-spec/latest/)).
- `os.environ["PATH"]` inside the server is not what the user's shell sees (table above). Resolve
  binaries through `shutil.which` **after** either reading the login-shell PATH or adding the
  platform defaults explicitly.
- Case-sensitive filesystem on Linux by default, case-insensitive on macOS APFS by default. Path
  comparisons in `security.py` must not assume either.
- `creationflags` is meaningless on POSIX. The equivalents are `start_new_session=True` (detach from
  the terminal's process group, needed so a `SIGINT` to the parent does not kill children) and
  `preexec_fn=os.setsid` on older code paths. `CREATE_NO_WINDOW` has **no** analogue and needs no
  replacement: POSIX has no window to suppress.

**Denylist.** `C:\Windows\System32` etc. become: macOS `/System`, `/Library/Apple`, `/usr/bin`,
`/bin`, `/sbin`, `/System/Applications`; Linux `/bin`, `/sbin`, `/usr/bin`, `/usr/sbin`, `/etc`,
`/boot`, `/proc`, `/sys`, `/dev`. Expressing them as data (per-OS lists in config) rather than code
keeps `security.py` unchanged in logic.

**Verdict.** **full** on both, with the `-lc` requirement as a hard correctness condition rather
than a detail.

---

## 12. Terminal/app detection and tunnel discovery (Tailscale, cloudflared)

**Windows today.** `watchdog.py:46-47` hardcodes
`C:\Program Files\Tailscale\tailscale.exe` and a cloudflared path; `.venv\Scripts\python.exe` for
the interpreter; the admin app's `/api/apps/open` imports `pygetwindow` (`admin.py:1424`).

**Terminal detection.** The portable signal is `TERM_PROGRAM`, set by most macOS/Linux terminals and
by Windows Terminal's ecosystem:

- WezTerm sets `TERM_PROGRAM=WezTerm` and documents it
  ([WezTerm shell integration docs](https://wezfurlong.org/wezterm/shell-integration.html)).
- Ghostty sets `TERM_PROGRAM=ghostty` — verified locally on this host (`TERM_PROGRAM=ghostty`).
- iTerm2 sets `TERM_PROGRAM=iTerm.app`; Terminal.app sets `TERM_PROGRAM=Apple_Terminal`.
- Windows Terminal sets `WT_SESSION` (a GUID), which is what the Windows path should keep using.

So: `WT_SESSION` on Windows, `TERM_PROGRAM` on macOS/Linux, `TERM` as the last-resort fallback
(`xterm-256color` under ssh/tmux). `[UNVERIFIED]` the exact `TERM_PROGRAM` value for every
terminal; treat unknown values as "unknown terminal" rather than failing.

**Tailscale.** macOS has two distributions, and only one puts a CLI on `PATH`:

- Standalone (download from tailscale.com): app bundle at `/Applications/Tailscale.app`, with the
  CLI inside at `/Applications/Tailscale.app/Contents/MacOS/Tailscale`, plus a `/usr/local/bin/tailscale`
  symlink. Local probe: **both exist** on this host
  (`/usr/local/bin/tailscale` is a symlink; `/Applications/Tailscale.app/Contents/MacOS/Tailscale`
  present).
- Mac App Store: sandboxed, no `/usr/local/bin` symlink; the binary lives only inside the bundle.
  See [Tailscale macOS variants](https://tailscale.com/kb/1065/macos-variants).

Therefore discovery on macOS is a candidate list, not a single `which`:
`shutil.which("tailscale")` → `/Applications/Tailscale.app/Contents/MacOS/Tailscale` →
`/opt/homebrew/bin/tailscale` → `/usr/local/bin/tailscale`. On Linux and Windows-with-scoop,
`shutil.which("tailscale")` alone is correct.

**cloudflared.** `cloudflared` is a plain binary on every platform; the documented installs are
`brew install cloudflared` on macOS (→ `/opt/homebrew/bin/cloudflared` on Apple silicon, which
exists on this host) and a `.deb`/binary on Linux
([Cloudflare docs](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)).
Local probe: `cloudflared` **absent** on this host, so absence must be a normal reported state, not
a crash. `shutil.which("cloudflared")` plus the Homebrew prefixes covers it.

**Python interpreter.** `.venv\Scripts\python.exe` → `.venv/bin/python` (`sys.executable` is better
than constructing either). `pythonw.exe` (windowless) has no analogue and needs none.

**`admin.py:1424`.** `pygetwindow` in `/api/apps/open` must move behind the platform seam for the
same import-blocker reasons as area 3.

**Verdict.** **full** on both, provided discovery is a candidate list with `shutil.which` first and
`/opt/homebrew/bin`, `/usr/local/bin`, and the app-bundle path as explicit fallbacks.

---

## Parity limits

Four things bound what any port can achieve. They are properties of the operating systems, not of
this codebase, and no amount of implementation work removes them.

### 1. macOS TCC — three separate grants, three failure modes

| Grant | Gates | Without it | Request API |
|---|---|---|---|
| **Screen Recording** | screenshots, window titles (`kCGWindowName`), ScreenCaptureKit | `screencapture` exits non-zero with "could not create image"; window list still enumerates but titles are absent | `CGPreflightScreenCaptureAccess` / `CGRequestScreenCaptureAccess` (`CGWindow.h`) |
| **Accessibility** | `CGEventPost` (mouse/keyboard), AX tree reads/writes, ⌃⌘Q lock | **silent no-op** for events; `kAXErrorAPIDisabled` (-25211) for AX calls | `AXIsProcessTrustedWithOptions` + `kAXTrustedCheckOptionPrompt` (`AXUIElement.h:55-74`) |
| **Automation (Apple Events)** | `osascript` driving another app (System Events, Finder) | error **-1743** ("not authorized to send Apple events") | first-use prompt; the entitlement `com.apple.security.automation.apple-events` is required for sandboxed apps |

Verified locally: `CGPreflightScreenCaptureAccess()` → `False`, `AXIsProcessTrusted()` → `False`,
System Events → `-1743`.

Consequences that must be encoded in the tools:

- **Never treat a silent no-op as success.** Input injection must gate on
  `AXIsProcessTrustedWithOptions(options=None)` before acting and return
  `needs-consent: grant Accessibility to <binary path> in System Settings → Privacy & Security → Accessibility`.
- **Grants are per-binary and survive updates only if the path/bundle identity is stable.** A venv
  interpreter path changes between machines, so the user re-grants per install. Report the actual
  resolved executable path in the message, or the user cannot find the right row in System Settings.
- TCC grants **cannot be scripted** — there is no supported `tccutil` write path (`tccutil` can only
  `reset`). The tool must instruct, never attempt.
- The two `notify_user`-style flows are unaffected: notifications, volume, clipboard text and
  clipboard images all worked with **no** grant (verified), so do not pre-emptively demand TCC for
  them.

### 2. Wayland — no global input, no global window control, no free screenshots

Three separate protocol gaps, each decisive:

| Need | Wayland reality | Consequence |
|---|---|---|
| Absolute cursor move / synthetic keys | `wl_pointer` is surface-local and relative; `xdotool` is X11/XTEST only; `wtype` needs compositor-specific `virtual-keyboard`; `ydotool` needs `/dev/uinput` write access | **none** without the RemoteDesktop portal (consent per session + PipeWire + D-Bus) |
| List/control windows | `ext-foreign-toplevel-list-v1` lists toplevels and nothing else — no activate/move/close requests | **none** without a portal |
| Screenshot | `grim` requires `wlr-screencopy` (wlroots compositors only; not Mutter/KWin); `gnome-screenshot` is X11-only and unmaintained; Pillow's XCB grab only sees XWayland | **needs-consent** via ScreenCast portal, or **none** |

One capability is display-server independent: **AT-SPI UI inspection works on Wayland**, because it
is a D-Bus bus, not a display protocol. Clipboard also works (`wl-copy`/`wl-paste`). Sound, battery,
metrics, processes, autostart, shell, tunnels: unaffected.

The plan's decision — X11 only, detect a Wayland session and return `UNAVAILABLE: Wayland session
detected; run under XWayland or log in to an X11 session` — is the correct trade. The detection
itself has a documented source: `XDG_SESSION_TYPE` and `XDG_SESSION_DESKTOP`, set by `pam_systemd`
(see `pam_systemd(8)`), plus `WAYLAND_DISPLAY` as a belt-and-braces check.

`[UNVERIFIED]`: the compositor-support matrix for `wtype` and for `zwp_virtual_keyboard_v1` on
current GNOME/KDE releases. It does not change the decision, only the wording if it is ever
revisited.

### 3. Linux distribution variability

There is no single Linux. The mechanisms above are spec-backed, but their *presence* varies:

- `pactl` needs PulseAudio or PipeWire's pulse shim; `amixer` needs ALSA. Pure-PipeWire-without-shim
  and pure-ALSA hosts each need a different command.
- `systemd-inhibit`, `systemctl --user`, `loginctl` need systemd. Non-systemd distros have no
  equivalent for inhibit/lock/suspend `[UNVERIFIED]`.
- `wmctrl` needs an EWMH-compliant window manager (all mainstream ones are; a bare `X` session with
  no WM is not).
- `xclip`/`xsel` may be absent by default; `wl-clipboard` likewise.
- AT-SPI needs `at-spi2-core` plus toolkit-side accessibility enabled
  (`GTK_A11Y`, `org.gnome.desktop.interface toolkit-accessibility`).
- `psutil` is the one dependency that removes a whole class of this: it is pure Python + libc, on
  PyPI, and its Linux backend is `[INFERENCE]` distro-independent wherever `/proc` and
  `/sys/class/power_supply` exist (i.e. all mainstream).

Design consequence: every Linux capability must be probed at startup (`shutil.which`, D-Bus
introspection, `/sys` presence) and reported as `UNAVAILABLE: <missing binary>`, never assumed. This
is the same `Capability` object the plan already specifies.

### 4. Retina / HiDPI coordinate spaces

Not a permission, a units bug. On a 2.0-backing-scale display:

- `CGDisplayPixelsWide()` and pyautogui `size()` report **1680×1050** (points).
- `screencapture`, ScreenCaptureKit and `CGDisplayModeGetPixelWidth()` report **3360×2100** (pixels).

Any tool that returns a screenshot together with a coordinate and expects the model to click it must
either (a) downscale the image to points before returning it, or (b) return the scale factor and
require callers to divide. Option (a) is safer: the model sees one consistent coordinate space.
`take_screenshot(max_width=…)` already downscales — but downscaling to an arbitrary width does not
restore point coordinates unless the target is exactly `pixel_width / backingScaleFactor`.

Multi-display makes it worse: two displays can have different backing scales, so a single global
scale factor is wrong. The correct model is per-display scale, applied to the region's display.

Windows has the same class of problem (per-monitor DPI awareness) and the current code sidesteps it
by using `pyautogui` for both size and click, which is self-consistent. macOS breaks that
consistency only because capture and injection use different APIs (CLI vs CGEvent). The fix is to
make the capture side report point coordinates.

### Summary of what cannot reach parity

- **Window titles on macOS without Screen Recording** — `kCGWindowName` is simply absent.
- **Per-window move/resize/close on macOS without Accessibility** — AX only.
- **Any input injection on macOS without Accessibility** — silent no-op.
- **Any GUI control on Wayland** — protocol-level, not a missing library.
- **Temperature/fan sensors on macOS** — private SMC API, no public interface.
- **Screen lock on macOS** — no supported API; display-off plus a password-policy check is the
  honest maximum.
- **UIA-depth element inspection anywhere but Windows** — AX and AT-SPI both expose less, and both
  depend on the target app opting into accessibility.

---

## Divergences from `docs/plans/cross-platform.md`

Four rows of the plan's backend matrix do not survive verification as written. Flagging rather than editing the
plan, since it is the decided spec:

| Plan row | Plan says | Evidence says |
|---|---|---|
| Lock (macOS) | `osascript` CGSession | **No `CGSession` binary on macOS 26**, and `login.framework`'s `login` symlink dangles. No supported CLI. Best available: `pmset displaysleepnow` + a password-policy check, or ⌃⌘Q via Accessibility. **partial**, not full. |
| Screenshot (macOS) | `screencapture -x` | Correct, but it is **needs-consent**, and `all_screens=True` is silently ignored on Darwin — `-D <display>` must be passed per monitor. Not "full". |
| Window management (macOS) | pyobjc NSWorkspace | Enumeration without titles + focus/quit is real; per-window close/move/resize needs Accessibility. **partial**. |
| UI inspection | "best-effort / UNAVAILABLE" | macOS AX is reachable and genuinely useful **with** Accessibility (needs-consent, not unavailable); Linux AT-SPI is **partial** and is the only GUI capability that works on Wayland. |

Two plan rows are conservative and can be upgraded: clipboard **images** are full on all three
(macOS needs no TCC), and sleep prevention on macOS is full via `caffeinate` **or** the IOKit
assertion (verified rc=0).

The plan's `shell` row (`zsh -lc`) and its tunnel-discovery choice (`shutil.which`) are confirmed,
with one addition: a LaunchAgent-started server has a 4-entry PATH, so `which` alone misses Homebrew.

---

## Sources

Grouped by what each one proves. Local `man` pages and SDK headers are from the verified host
(macOS 26.x, `MacOSX27.sdk`) and are cited inline by page and symbol name.

**Apple — permissions**

- Control access to accessibility features — https://support.apple.com/guide/security/control-access-to-accessibility-features-sec7f8b1c93d/web
- Control access to screen and system audio recording — https://support.apple.com/guide/security/control-access-to-screen-and-system-audio-recording-sec7f8b1c93d/web
- Apple Events entitlement — https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.automation.apple-events

**Apple — APIs (headers in `MacOSX27.sdk`)**

- `CGWindow.h` — `CGWindowListCopyWindowInfo`, `kCGWindowName` "If present", `CGPreflightScreenCaptureAccess`, `CGRequestScreenCaptureAccess`, `SCREEN_CAPTURE_OBSOLETE(10.5, 14.4, 15.0)`
- `CGDirectDisplay.h` — `CGGetActiveDisplayList`, `CGGetOnlineDisplayList`, `CGDisplayCreateImage` (obsolete 15.0), `CGDisplayModeGetPixelWidth`
- `CGEvent.h` — key events delivered only when accessibility is enabled; `CGEventPost`
- `AXUIElement.h:55-74` — `AXIsProcessTrustedWithOptions`, `kAXTrustedCheckOptionPrompt`
- `AXError.h` — `kAXErrorAPIDisabled` (-25211)
- `NSRunningApplication.h:148` — `activateWithOptions:`, `terminate`
- `IOKit/pwr_mgt/IOPMLib.h` — `IOPMAssertionCreateWithName`, `kIOPMAssertionTypeNoDisplaySleep`, "no special privileges"
- `ScreenCaptureKit/SCShareableContent.h` (12.3+), `SCScreenshotManager.h` (14.0+)
- Apple developer docs index for the above — https://developer.apple.com/documentation/coregraphics

**Apple — CLI (local man pages)**

- `screencapture(1)` — `-D`, `-R`, `-l`, `-x`, `-o`
- `pmset(1)` — `sleepnow`, `displaysleepnow`, `-g batt`, `-g assertions`
- `caffeinate(1)` — `-d`, `-i`, `-s`, `-u`, `-t`, `caffeinate -i <cmd>`
- `launchctl(1)`, `launchd.plist(5)` — `RunAtLoad`, `KeepAlive`, `bootstrap`/`bootout`/`print`
- `open(1)`

**Libraries (vendor source)**

- Pillow `ImageGrab` — https://github.com/python-pillow/Pillow/blob/main/src/PIL/ImageGrab.py (Darwin `screencapture`, Linux XCB + `gnome-screenshot`/`grim`/`spectacle` fallback, clipboard flavours)
- pyautogui macOS backend — https://github.com/asweigart/pyautogui/blob/master/pyautogui/_pyautogui_osx.py
- pyautogui X11 backend — https://github.com/asweigart/pyautogui/blob/master/pyautogui/_pyautogui_x11.py
- pyperclip — https://github.com/asweigart/pyperclip/blob/master/src/pyperclip/__init__.py
- pygetwindow — https://github.com/asweigart/pygetwindow (`__init__.py` darwin branch, `_pygetwindow_macos.py` `NotImplementedError`)
- psutil — https://github.com/giampaolo/psutil (`_psosx.py`, `_pslinux.py`)
- wl-clipboard — https://github.com/bugaevc/wl-clipboard
- grim — https://github.com/emersion/grim (requires `wlr-screencopy`; "works great with slurp and with sway")

**freedesktop / systemd / kernel / Wayland**

- Desktop Application Autostart Specification — https://specifications.freedesktop.org/autostart-spec/latest/
- Desktop Entry Specification — https://specifications.freedesktop.org/desktop-entry-spec/latest/
- XDG Base Directory Specification — https://specifications.freedesktop.org/basedir-spec/latest/
- Desktop Notifications Specification — https://specifications.freedesktop.org/notification-spec/latest/
- `systemd-inhibit(1)` — `--what=idle:sleep:shutdown`, `--mode=block`
- `systemctl(1)` — `is-enabled` exit codes; `systemd.special(7)` — `graphical-session.target` (v234)
- `loginctl(1)` — `lock-session` (v233)
- `pam_systemd(8)` — sets `XDG_SESSION_TYPE`, `XDG_SESSION_DESKTOP`
- Kernel `Documentation/ABI/testing/sysfs-class-power` — `CAPACITY`, `STATUS`
- XTEST protocol — https://www.x.org/releases/X11R7.7/doc/xextproto/xtest.html
- `xdotool(1)`, `wmctrl(1)`, `xrandr(1)`, `xclip(1)`, `xdg-open(1)`, `gio(1)`, `notify-send(1)`, `pactl(1)`, `amixer(1)`
- Wayland `wayland.xml` — `wl_pointer` surface-local/relative motion
- `ext-foreign-toplevel-list-v1` — https://gitlab.freedesktop.org/wayland/wayland-protocols/-/blob/main/staging/ext-foreign-toplevel-list/ext-foreign-toplevel-list-v1.xml (list + `stop`/`destroy` only)
- ScreenCast portal — https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.ScreenCast.html
- RemoteDesktop portal — https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html

**Vendors**

- Tailscale macOS variants — https://tailscale.com/kb/1065/macos-variants
- Cloudflare `cloudflared` downloads — https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
- WezTerm shell integration (`TERM_PROGRAM`) — https://wezfurlong.org/wezterm/shell-integration.html

**Marked UNVERIFIED in this document**

- `wtype` / `zwp_virtual_keyboard_v1` compositor support matrix on current GNOME/KDE.
- `osascript` notification attribution and whether a LaunchAgent-launched `osascript` triggers an
  Automation prompt.
- Whether macOS `set volume` requires any permission on all OS versions (worked without TCC here).
- `pmset displaysleepnow` / ScreenSaverEngine locking behaviour — depends on the user's
  "require password immediately" setting.
- Behaviour of inhibit/lock/suspend on non-systemd Linux distributions.
- `psutil` distro-independence beyond `/proc` and `/sys/class/power_supply` presence.
- macOS multi-display `screencapture` output composition — untestable without Screen Recording.
