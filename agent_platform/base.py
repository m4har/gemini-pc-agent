"""The platform seam: one interface every OS-specific call goes through.

Tools never import `ctypes`, `pygetwindow`, `pyautogui`, `win32ts`, or an OS
binary directly. They call a method here and get data back, or an
`Unavailable` result carrying the reason and what the user must do about it.

Two rules hold for every backend:

  1. A method returns data or `Unavailable`. It never returns a bare boolean
     and never raises because a capability is absent from this host.
  2. `UNAVAILABLE:` is the tool-facing prefix for `Unavailable`, distinct from
     `OK:` and `ERROR:`. A missing capability is not an error and not success.

An exception is still allowed for a bug (a bad argument, a crashed library).
Absence of a feature is not a bug.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, Sequence, runtime_checkable


# --------------------------------------------------------------------------
# Result type
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Unavailable:
    """A capability this host cannot provide, and what would change that.

    `reason` says what is missing in the user's language ("no X11 display",
    "Accessibility permission not granted"). `remediation` says what to do,
    or `None` when nothing can be done on this platform.
    """

    capability: str
    reason: str
    remediation: str | None = None

    def message(self) -> str:
        """Render as the tool-facing `UNAVAILABLE:` line."""
        if self.remediation:
            return f"UNAVAILABLE: {self.reason} {self.remediation}"
        return f"UNAVAILABLE: {self.reason}"


# A backend method returns the data it was asked for, or Unavailable.
Result = Any


@dataclass(frozen=True, slots=True)
class WindowInfo:
    """A top-level window as the seam exposes it.

    `handle` is the platform's native identity rendered as text: pygetwindow's
    `_hWnd` on Windows (`0x...`), an X11 window id, a CGWindow number. Tools
    print it verbatim, so the Windows rendering must stay byte-identical.
    """

    handle: str
    title: str
    active: bool = False


@dataclass(frozen=True, slots=True)
class WindowGeometry:
    """A window's rectangle on screen, in the space `mouse_move` uses."""

    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class MonitorBounds:
    """One monitor's rectangle in screen coordinates."""

    left: int
    top: int
    right: int
    bottom: int


@dataclass(frozen=True, slots=True)
class MousePosition:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class MouseClick:
    button: str
    clicks: int
    double: bool
    interval: float


@dataclass(frozen=True, slots=True)
class MouseDrag:
    start_x: int
    start_y: int
    end_x: int
    end_y: int
    button: str
    duration: float


@dataclass(frozen=True, slots=True)
class BatteryState:
    power: str
    percent: str
    remaining: str
    saver: str


@dataclass(frozen=True, slots=True)
class SystemMetrics:
    """The metrics `get_system_info` and the dashboard read.

    `ram_used_pct` is an integer percentage on Windows (from
    `dwMemoryLoad`); `cpu_pct` is a float for the dashboard sampler and a
    string for the tool, which formats it as `n/a` when psutil is absent.
    """

    ram_total_gb: float
    ram_free_gb: float
    ram_used_pct: int
    cpu_pct: float
    cpu_pct_display: Any
    process_count: Any


# --------------------------------------------------------------------------
# The Protocol
# --------------------------------------------------------------------------


@runtime_checkable
class PlatformBackend(Protocol):
    """Everything the tools need from the operating system.

    Grouped the way the tools use it. Each method documents the exact return
    shape its Windows implementation must preserve.
    """

    name: str
    """Short OS name: "windows", "macos", "linux"."""

    # -- desktop session ---------------------------------------------------

    def require_desktop(self) -> None:
        """Raise `RuntimeError` unless this process owns a usable desktop.

        This is a gate, not a capability report: the eleven GUI tools call it
        first and their existing `RuntimeError` propagates to the client.
        """
        ...

    # -- screenshot --------------------------------------------------------

    def list_monitors(self) -> Sequence[MonitorBounds] | Unavailable:
        """All connected monitors, in screen coordinates."""
        ...

    def capture_screen(
        self,
        *,
        window_title: str = "",
        region: str = "",
        monitor: int | None = None,
    ) -> Any:
        """Capture a PIL image, plus the screen-coordinate origin of the crop.

        Returns `(image, (origin_x, origin_y))` or `Unavailable`.
        """
        ...

    def screen_size(self) -> tuple[int, int] | Unavailable:
        """Primary screen size in the coordinate space mouse calls use."""
        ...

    def cursor_position(self) -> MousePosition | Unavailable:
        """Current cursor position in the same space as `screen_size`."""
        ...

    def cursor_on_screen(self, x: int, y: int) -> bool | Unavailable:
        """Whether a coordinate lies on a screen."""
        ...

    # -- mouse -------------------------------------------------------------

    def mouse_move(self, x: int, y: int, duration: float) -> str:
        """Move the cursor and return the tool's success line."""
        ...

    def mouse_click(self, x: int | None, y: int | None, click: MouseClick) -> str:
        """Click, optionally moving first, and return the tool's line."""
        ...

    def mouse_drag(self, drag: MouseDrag) -> str:
        """Press, drag and release; return the tool's line."""
        ...

    def mouse_scroll(self, clicks: int, x: int | None, y: int | None) -> str:
        """Scroll the wheel; return the tool's line."""
        ...

    # -- keyboard ----------------------------------------------------------

    def type_text(self, text: str, use_clipboard: bool, press_enter: bool) -> str | Unavailable:
        """Type into the focused window; return the tool's line."""
        ...

    def press_key(self, key: str) -> str | Unavailable:
        """Press a key or combination; return the tool's line."""
        ...

    def key_aliases(self) -> dict[str, str]:
        """Tool-facing key names mapped to this platform's key names."""
        ...

    # -- windows -----------------------------------------------------------

    def list_windows(self) -> Sequence[Any] | Unavailable:
        """Raw window records for the tool layer to filter and render."""
        ...

    def find_window(self, title_filter: str) -> Any | None:
        """First window whose title contains `title_filter`, or None."""
        ...

    def window_handle(self, win: Any) -> str:
        """The handle text `list_windows` prints for a window."""
        ...

    # Window mutation. Each returns the tool's line or `Unavailable`, so the
    # tool layer never touches a platform object directly — the pygetwindow
    # API that Windows exposes does not exist on X11 or Quartz.
    def window_geometry_of(self, win: Any) -> "WindowGeometry | Unavailable":
        """Position and size of a window, in screen coordinates."""
        ...

    def focus_window(self, win: Any) -> str | Unavailable:
        """Raise and focus a window; return the tool's line."""
        ...

    def close_window(self, win: Any) -> str | Unavailable:
        """Ask a window to close; return the tool's line."""
        ...

    def move_resize_window(
        self, win: Any, x: int | None, y: int | None, width: int | None, height: int | None
    ) -> str | Unavailable:
        """Move and/or resize; return the tool's line."""
        ...

    def set_window_state(self, win: Any, state: str) -> str | Unavailable:
        """`minimize`, `maximize`, `restore`, `snap_left`, `snap_right`."""
        ...

    # -- clipboard ---------------------------------------------------------

    def clipboard_get(self) -> str | Unavailable:
        """Current clipboard text (may be empty)."""
        ...

    def clipboard_set(self, text: str) -> None | Unavailable:
        """Replace clipboard text."""
        ...

    def clipboard_image(self) -> Any | Unavailable:
        """A PIL image from the clipboard, or `Unavailable`."""
        ...

    # -- shell / processes -------------------------------------------------

    def shell_command(self, command: str, shell: str) -> list[str]:
        """argv that runs `command` in the named shell."""
        ...

    def shell_names(self) -> list[str]:
        """Shells this platform accepts, the default first."""
        ...

    def resolve_shell(self, shell: str) -> str | Unavailable:
        """Pick a shell the user asked for, or explain why it is not here.

        An empty request means "the platform default" — `shell_names()[0]`.
        A named shell that is not installed is `Unavailable`, not a crash:
        asking for `zsh` on a Linux box without it should say so and name what
        is installed.
        """
        available = self.shell_names()
        wanted = (shell or "").strip().lower()
        if not wanted:
            return available[0]
        if wanted in available and self._shell_exists(wanted):
            return wanted
        return Unavailable(
            f"shell.{wanted}",
            f"The {wanted!r} shell is not available on this {self.name} host.",
            f"Installed and accepted shells: {', '.join(available)}.",
        )

    def _shell_exists(self, shell: str) -> bool:
        """Whether the named shell can actually be executed here."""
        return True

    def spawn_shell(self, command: str, shell: str) -> dict[str, Any]:
        """Keyword arguments for `subprocess.run`/`Popen` on this platform."""
        ...

    def headless_kwargs(self) -> dict[str, Any]:
        """`subprocess` kwargs that keep a child from opening a console window.

        For synchronous helpers like `git` that must not flash a window on
        Windows. POSIX has nothing to suppress.
        """
        ...

    def hidden_console_kwargs(self) -> dict[str, Any]:
        """The same thing for a short helper process the tools spawn.

        Windows needs `CREATE_NO_WINDOW` or a black box flashes over the user's
        screen. POSIX has nothing to suppress, so the tools stop carrying a
        Windows constant and ask here instead.
        """
        ...

    def list_processes(self, name_filter: str) -> str:
        """The tool's process listing."""
        ...

    def kill_process(self, pid: int, force: bool) -> str:
        """The tool's kill result."""
        ...

    def kill_pid_tree(self, pid: int) -> None:
        """Best-effort process-tree termination used by the job manager."""
        ...

    def pid_alive(self, pid: int) -> bool:
        """Whether a process with this pid still exists."""
        ...

    def open_target(self, target: str, arguments: str) -> str:
        """The `open_application` result."""
        ...

    # -- metrics -----------------------------------------------------------

    def metrics(self) -> SystemMetrics | Unavailable:
        """CPU, RAM and process counts."""
        ...

    def cpu_percent(self) -> float:
        """Sampled CPU load for the dashboard, 0.0 when unmeasurable."""
        ...

    def disk_roots(self) -> Sequence[str]:
        """Filesystem roots to report free space for."""
        ...

    def disk_usage(self, root: str) -> tuple[float, float, float]:
        """(total_gb, free_gb, used_pct) for a root."""
        ...

    def session_user(self) -> str:
        """The logged-in user's name, as `get_system_info` reports it."""
        ...

    def session_name(self) -> str:
        """The session identifier, as `get_system_info` reports it."""
        ...

    # -- power -------------------------------------------------------------

    def battery_state(self) -> BatteryState | Unavailable:
        """Battery and AC state for `get_battery_info`."""
        ...

    def prevent_sleep(self, enabled: bool, keep_display_on: bool) -> str | Unavailable:
        """Toggle sleep prevention; return the tool's line."""
        ...

    def set_volume(self, action: str, steps: int) -> str | Unavailable:
        """Change master volume; return the tool's line."""
        ...

    def lock_screen(self) -> str | Unavailable:
        """Lock the desktop; return the tool's line."""
        ...

    # -- autostart ---------------------------------------------------------

    def autostart_path(self) -> str | Unavailable:
        """Where this platform records "run at login" for this app."""
        ...

    def autostart_enabled(self) -> bool | Unavailable:
        """Whether the autostart entry exists."""
        ...

    def set_autostart(self, enabled: bool) -> Any:
        """Install or remove the autostart entry."""
        ...

    # -- notification ------------------------------------------------------

    def notify(self, title: str, message: str) -> tuple[bool, str]:
        """Desktop notification: (delivered, detail)."""
        ...

    # -- binaries ----------------------------------------------------------

    def find_binary(self, name: str) -> str | None:
        """Locate an external executable for the tunnel/watchdog."""
        ...

    # -- platform glue -----------------------------------------------------

    def creation_flags(self, *, new_group: bool = False, detached: bool = False) -> int:
        """`subprocess` creation flags for a detached helper process."""
        ...

    def ignore_console_signals(self) -> None:
        """Make the watchdog immune to console teardown."""
        ...

    def venv_python(self) -> str:
        """The interpreter the watchdog should spawn children with."""
        ...

    # -- capability reporting ----------------------------------------------

    def capability_probes(self) -> dict[str, Any]:
        """What this host can do, keyed by `agent_platform.caps.CAPABILITIES`.

        Every backend answers for every name: a capability it does not
        implement is `unsupported` with a reason, never absent. That is what
        keeps `UNAVAILABLE:` messages specific instead of generic.
        """
        ...
