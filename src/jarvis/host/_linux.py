"""Linux implementations of the simple host primitives.

Uses tools that ship with most desktops (xdg-open, wmctrl, xclip/xsel, wl-copy,
pactl/amixer, notify-send, grim/scrot) and pynput for global hotkeys. Anything
that needs a display server is best-effort: on a headless or unsupported session
the function raises ToolError so callers can report it instead of crashing.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from ..errors import ToolError


def _run(argv: list[str], *, text_in: str | None = None, timeout: float = 15) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, input=text_in, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=False,
                              stdin=subprocess.DEVNULL if text_in is None else None)
    except FileNotFoundError as exc:
        raise ToolError(f"{Path(argv[0]).name} is not available on this Linux system.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{Path(argv[0]).name} did not answer within {int(timeout)} s.") from exc


def _which(*names: str) -> str | None:
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def _is_wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY"))


# -- opening ----------------------------------------------------------------------------------------

def open_target(target: str) -> None:
    done = _run(["xdg-open", target], timeout=15)
    if done.returncode != 0:
        raise OSError((done.stderr or done.stdout or "xdg-open failed").strip()[:200])


# -- clipboard --------------------------------------------------------------------------------------

def _clip_tools() -> tuple[str | None, str | None]:
    """Return (getter, setter) command names."""
    if _is_wayland():
        return _which("wl-paste"), _which("wl-copy")
    return _which("xclip", "xsel"), _which("xclip", "xsel")


def clipboard_get() -> str | None:
    if _is_wayland():
        tool = _which("wl-paste")
        if not tool:
            return None
        done = _run([tool, "-t", "text/plain"], timeout=5)
        return done.stdout if done.returncode == 0 else None
    tool = _which("xclip")
    if tool:
        done = _run([tool, "-selection", "clipboard", "-o"], timeout=5)
        return done.stdout if done.returncode == 0 else None
    tool = _which("xsel")
    if tool:
        done = _run([tool, "--clipboard", "--output"], timeout=5)
        return done.stdout if done.returncode == 0 else None
    return None


def clipboard_set(text: str) -> None:
    if _is_wayland():
        tool = _which("wl-copy")
        if not tool:
            raise ToolError("wl-copy is not installed (install wl-clipboard).")
        done = _run([tool], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("The clipboard could not be changed.")
        return
    tool = _which("xclip")
    if tool:
        done = _run([tool, "-selection", "clipboard"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("The clipboard could not be changed.")
        return
    tool = _which("xsel")
    if tool:
        done = _run([tool, "--clipboard", "--input"], text_in=text, timeout=5)
        if done.returncode != 0:
            raise ToolError("The clipboard could not be changed.")
        return
    raise ToolError("No clipboard tool found (install xclip or xsel).")


def clipboard_change_count() -> int | None:
    return None


# -- sound ------------------------------------------------------------------------------------------

def play_wav(wav: bytes) -> None:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(wav)
        path = tmp.name
    try:
        player = _which("paplay", "aplay")
        if not player:
            raise ToolError("No audio player found (install pulseaudio-utils or alsa-utils).")
        done = _run([player, path], timeout=180)
        if done.returncode != 0:
            raise ToolError((done.stderr or done.stdout or "audio playback failed").strip()[:200])
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def beep(freq: int, ms: int) -> None:
    rate = 22050
    n = max(1, int(rate * ms / 1000))
    fade = max(1, int(rate * 0.008))
    samples = [int(32767 * 0.35 * min(1.0, i / fade, (n - i) / fade) *
               __import__("math").sin(2 * __import__("math").pi * freq * i / rate))
               for i in range(n)]
    buffer = __import__("io").BytesIO()
    import wave as _wave
    with _wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(__import__("struct").pack(f"<{len(samples)}h", *samples))
    play_wav(buffer.getvalue())


# -- session ----------------------------------------------------------------------------------------

def lock_screen() -> None:
    for cmd in (["loginctl", "lock-session"], ["xdg-screensaver", "lock"], ["gnome-screensaver-command", "-l"]):
        if _which(cmd[0]):
            done = _run(cmd, timeout=10)
            if done.returncode == 0:
                return
    raise ToolError("Could not lock the screen (no supported locker found).")


def foreground_app() -> dict[str, Any] | None:
    tool = _which("xdotool")
    if not tool:
        return None
    try:
        wid = subprocess.check_output([tool, "getactivewindow"], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        return None
    title = ""
    pid = 0
    try:
        title = subprocess.check_output([tool, "getwindowname", wid], text=True, stderr=subprocess.DEVNULL).strip()
    except Exception:
        pass
    try:
        pid = int(subprocess.check_output([tool, "getwindowpid", wid], text=True, stderr=subprocess.DEVNULL).strip())
    except Exception:
        pid = 0
    process = ""
    if pid:
        try:
            process = Path(f"/proc/{pid}/comm").read_text().strip()
        except OSError:
            process = ""
    return {"title": title, "process": process, "pid": pid}


# -- volume / media (used by tools/media.py on Linux) ----------------------------------------------

def _default_sink() -> str | None:
    tool = _which("pactl")
    if not tool:
        return None
    done = _run([tool, "info"], timeout=5)
    for line in done.stdout.splitlines():
        if line.startswith("Default Sink:"):
            return line.split(":", 1)[1].strip()
    return None


def volume(percent: int | None, change: int | None, mute: bool | None) -> dict[str, Any]:
    tool = _which("pactl")
    if not tool:
        amixer = _which("amixer")
        if not amixer:
            raise ToolError("No volume tool found (install pulseaudio-utils or alsa-utils).")
        if percent is not None:
            _run([amixer, "set", "Master", f"{max(0, min(100, percent))}%"], timeout=5)
        elif change is not None:
            sign = "+" if change >= 0 else ""
            _run([amixer, "set", "Master", f"{sign}{change}%"], timeout=5)
        if mute is True:
            _run([amixer, "set", "Master", "mute"], timeout=5)
        elif mute is False:
            _run([amixer, "set", "Master", "unmute"], timeout=5)
        return {"volume_percent": percent, "muted": bool(mute) if mute is not None else False}
    sink = _default_sink()
    if sink is None:
        raise ToolError("No default audio sink found.")
    if percent is not None:
        _run([tool, "set-sink-volume", sink, f"{max(0, min(100, percent))}%"], timeout=5)
    elif change is not None:
        sign = "+" if change >= 0 else ""
        _run([tool, "set-sink-volume", sink, f"{sign}{change}%"], timeout=5)
    if mute is True:
        _run([tool, "set-sink-mute", sink, "1"], timeout=5)
    elif mute is False:
        _run([tool, "set-sink-mute", sink, "0"], timeout=5)
    done = _run([tool, "get-sink-volume", sink], timeout=5)
    level = None
    for line in done.stdout.splitlines():
        if "%" in line:
            try:
                level = int(line.split("%")[0].split()[-1])
            except ValueError:
                pass
            break
    muted = False
    done2 = _run([tool, "get-sink-mute", sink], timeout=5)
    if "yes" in done2.stdout.lower():
        muted = True
    return {"volume_percent": level if level is not None else percent, "muted": muted}


def media_key(action: str) -> None:
    if action not in ("play_pause", "next", "previous", "stop"):
        raise ToolError("Unknown media action.")
    playerctl = _which("playerctl")
    if playerctl:
        cmd_map = {"play_pause": "play-pause", "next": "next", "previous": "previous", "stop": "stop"}
        done = _run([playerctl, cmd_map[action]], timeout=5)
        if done.returncode == 0:
            return
    xdotool = _which("xdotool")
    if xdotool:
        key_map = {"play_pause": "XF86AudioPlay", "next": "XF86AudioNext", "previous": "XF86AudioPrev", "stop": "XF86AudioStop"}
        _run([xdotool, "key", key_map[action]], timeout=5)
        return
    raise ToolError("No media control tool found (install playerctl or xdotool).")


# -- apps / windows ---------------------------------------------------------------------------------

def list_apps() -> list[dict[str, str]]:
    apps: dict[str, dict[str, str]] = {}
    dirs = [Path("/usr/share/applications"), Path("/usr/local/share/applications"),
            Path.home() / ".local/share/applications"]
    for d in dirs:
        try:
            entries = sorted(d.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.suffix != ".desktop":
                continue
            try:
                text = entry.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            name = ""
            exec_cmd = ""
            hidden = False
            for line in text.splitlines():
                if line.startswith("Name=") and not name:
                    name = line.split("=", 1)[1]
                elif line.startswith("Exec=") and not exec_cmd:
                    exec_cmd = line.split("=", 1)[1]
                elif line.startswith("NoDisplay=") and line.split("=", 1)[1].strip().lower() == "true":
                    hidden = True
                elif line.startswith("Hidden=") and line.split("=", 1)[1].strip().lower() == "true":
                    hidden = True
            if hidden or not name:
                continue
            apps.setdefault(name.lower(), {"name": name, "app_id": exec_cmd or name})
    return list(apps.values())


def list_windows() -> tuple[list[dict[str, Any]], str]:
    note = ""
    rows: list[dict[str, Any]] = []
    wmctrl = _which("wmctrl")
    if not wmctrl:
        return rows, "wmctrl is not installed; window list unavailable."
    done = _run([wmctrl, "-l", "-p"], timeout=10)
    active = ""
    xdotool = _which("xdotool")
    if xdotool:
        try:
            active = subprocess.check_output([xdotool, "getactivewindow"], text=True, stderr=subprocess.DEVNULL).strip()
        except Exception:
            active = ""
    for line in done.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) < 4:
            continue
        wid_hex, desktop, pid_str, title = parts
        try:
            pid = int(pid_str)
        except ValueError:
            pid = 0
        try:
            wid_int = int(wid_hex, 16)
        except ValueError:
            wid_int = 0
        process = ""
        if pid:
            try:
                process = Path(f"/proc/{pid}/comm").read_text().strip()
            except OSError:
                process = ""
        rows.append({
            "id": wid_int or len(rows) + 1,
            "title": title.strip(),
            "process": process,
            "pid": pid,
            "minimized": False,
            "focused": (str(wid_int) == active) if active else False,
            "rect": [0, 0, 0, 0],
        })
    return rows, note


def window_action(win: dict[str, Any], action: str) -> None:
    wid = win.get("id")
    wmctrl = _which("wmctrl")
    xdotool = _which("xdotool")
    if action == "focus":
        if wmctrl:
            _run([wmctrl, "-i", "-a", hex(wid) if isinstance(wid, int) else str(wid)], timeout=5)
        elif xdotool:
            _run([xdotool, "windowactivate", str(wid)], timeout=5)
        return
    if action == "minimize":
        if wmctrl:
            _run([wmctrl, "-i", "-r", hex(wid) if isinstance(wid, int) else str(wid), "-b", "add,hidden"], timeout=5)
        return
    if action == "maximize":
        if wmctrl:
            _run([wmctrl, "-i", "-r", hex(wid) if isinstance(wid, int) else str(wid), "-b", "add,maximized_vert,maximized_horz"], timeout=5)
        return
    if action == "restore":
        if wmctrl:
            _run([wmctrl, "-i", "-r", hex(wid) if isinstance(wid, int) else str(wid), "-b", "remove,hidden"], timeout=5)
        return
    if action == "close":
        if wmctrl:
            _run([wmctrl, "-i", "-c", hex(wid) if isinstance(wid, int) else str(wid)], timeout=5)
        elif xdotool:
            _run([xdotool, "windowclose", str(wid)], timeout=5)
        return
    raise ToolError(f"Unknown window action: {action}")


# -- settings ---------------------------------------------------------------------------------------

def settings_uri(page: str) -> str:
    mapping = {
        "wifi": "wifi", "network": "network", "bluetooth": "bluetooth", "display": "display",
        "sound": "sound", "notifications": "notifications", "power": "power", "battery": "power",
        "about": "info-overview",
    }
    target = mapping.get(page, page)
    gnome = _which("gnome-control-center")
    if gnome:
        return f"gnome-control-center://{target}"
    return ""


# -- search / diagnostics --------------------------------------------------------------------------

def find_files(query: str, max_results: int, root: str = "") -> list[str]:
    tool = _which("locate", "find")
    if tool and tool.endswith("locate"):
        done = _run(["locate", "-l", str(max_results), query], timeout=15)
        return [l for l in done.stdout.splitlines() if l.strip()][:max_results]
    base = root or str(Path.home())
    done = _run(["find", base, "-iname", f"*{query}*", "-maxdepth", "6"], timeout=20)
    return [l for l in done.stdout.splitlines() if l.strip()][:max_results]


def recent_errors(count: int) -> list[str]:
    tool = _which("journalctl")
    if tool:
        done = _run(["journalctl", "-p", "3", "-n", str(count), "--no-pager"], timeout=15)
        lines = [l.strip()[:300] for l in done.stdout.splitlines() if l.strip()]
        return lines[-count:]
    return ["(no system log tool available)"]


def service_status(name: str) -> dict[str, Any]:
    tool = _which("systemctl")
    if not tool:
        raise ToolError("systemctl is not available.")
    done = _run(["systemctl", "status", name, "--no-pager"], timeout=10)
    return {"service": name, "state": "OK" if done.returncode == 0 else "FAIL",
            "raw": (done.stdout or done.stderr).strip()[:1000]}


# -- accessibility / hotkeys stubs -----------------------------------------------------------------

def accessibility_granted() -> bool | None:
    return None


def screen_recording_granted() -> bool | None:
    return None
