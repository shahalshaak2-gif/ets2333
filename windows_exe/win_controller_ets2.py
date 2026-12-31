#!/usr/bin/env python3
"""
WinController - Euro Truck Simulator 2 (ETS2) Custom Edition
============================================================
Supports 3 Connection Modes:
  1. USB Cable (Zero-Lag) : Persistent TCP_NODELAY stream on port 8767
                            (works via `adb reverse tcp:8767 tcp:8767` or USB Tethering)
  2. Wi-Fi (LAN)          : Low-latency UDP (port 8766) + Web Cockpit (port 8765)
  3. Bluetooth            : Native Windows RFCOMM server (channel 4)

Features:
  - DirectInput Hardware ScanCode input (works with ETS2 out of the box)
  - Full Press & Hold + Proportional Pedal support (Gas/Brake 0.0..1.0)
  - Optional Xbox 360 Virtual Analog Mode (`pip install vgamepad`) for true
    analog steering wheel and analog gas/brake pedals in ETS2

Run:
    python win_controller_ets2.py
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

IS_WINDOWS = sys.platform == "win32"

try:
    import vgamepad as vg  # type: ignore

    HAS_VGAMEPAD = True
except Exception:
    vg = None
    HAS_VGAMEPAD = False

# ---------------------------------------------------------------------------
# Windows DirectInput Hardware ScanCodes (ETS2 Compatible)
# ---------------------------------------------------------------------------

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

SCAN_CODES: dict[str, tuple[int, bool]] = {
    "esc": (0x01, False),
    "1": (0x02, False),
    "2": (0x03, False),
    "3": (0x04, False),
    "q": (0x10, False),
    "w": (0x11, False),
    "e": (0x12, False),
    "r": (0x13, False),
    "t": (0x14, False),
    "p": (0x19, False),
    "lbracket": (0x1A, False),
    "rbracket": (0x1B, False),
    "enter": (0x1C, False),
    "lctrl": (0x1D, False),
    "a": (0x1E, False),
    "s": (0x1F, False),
    "d": (0x20, False),
    "f": (0x21, False),
    "h": (0x23, False),
    "k": (0x25, False),
    "l": (0x26, False),
    "lshift": (0x2A, False),
    "c": (0x2E, False),
    "b": (0x30, False),
    "n": (0x31, False),
    "m": (0x32, False),
    "space": (0x39, False),
    "f3": (0x3D, False),
    "up": (0x48, True),
    "down": (0x50, True),
    "left": (0x4B, True),
    "right": (0x4D, True),
}

ETS2_KEYMAP: dict[str, str] = {
    "gas": "w",
    "brake": "s",
    "steer_left": "a",
    "steer_right": "d",
    "engine": "e",
    "handbrake": "space",
    "blinker_left": "lbracket",
    "blinker_right": "rbracket",
    "hazards": "f",
    "lights": "l",
    "highbeam": "k",
    "wipers": "p",
    "horn": "h",
    "airhorn": "n",
    "cruise": "c",
    "eng_brake": "b",
    "shift_up": "lshift",
    "shift_down": "lctrl",
    "trailer": "t",
    "cam_cabin": "1",
    "cam_chase": "2",
    "map": "m",
    "advisor": "f3",
    "pause": "esc",
}

if IS_WINDOWS:
    ULONG_PTR = ctypes.POINTER(ctypes.c_ulong)

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", ctypes.c_ulong),
            ("wParamL", ctypes.c_ushort),
            ("wParamH", ctypes.c_ushort),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("_union",)
        _fields_ = [("type", ctypes.c_ulong), ("_union", _INPUT_UNION)]

    _send_input = ctypes.windll.user32.SendInput
    _send_input.argtypes = (ctypes.c_uint, ctypes.POINTER(INPUT), ctypes.c_int)
    _send_input.restype = ctypes.c_uint


class Ets2InputDriver:
    """Drives Euro Truck Simulator 2 via DirectInput ScanCodes or Xbox 360 vgamepad."""

    def __init__(self, logger: Optional[Callable[[str], None]] = None) -> None:
        self._log = logger or (lambda msg: None)
        self._lock = threading.Lock()
        self.mode = "keyboard"
        self.drive_scheme = "wasd"
        self.keymap = dict(ETS2_KEYMAP)

        self._held_keys: set[str] = set()
        self._xbox_pad: Any = None
        self._steer_val: float = 0.0
        self._gas_val: float = 0.0
        self._brake_val: float = 0.0

    def set_mode(self, mode: str) -> tuple[bool, str]:
        with self._lock:
            self.release_all()
            if mode == "xbox360":
                if not HAS_VGAMEPAD:
                    return False, "vgamepad not installed (pip install vgamepad)"
                try:
                    if self._xbox_pad is None:
                        self._xbox_pad = vg.VX360Gamepad()
                    self.mode = "xbox360"
                    self._log("[Driver] Xbox 360 Analog Wheel/Pedals active")
                    return True, "Xbox 360 Analog Mode"
                except Exception as exc:
                    return False, f"ViGEmBus error: {exc}"
            self.mode = "keyboard"
            self._log("[Driver] ETS2 Keyboard (ScanCode) active")
            return True, "ETS2 Keyboard (ScanCode)"

    def set_drive_scheme(self, scheme: str) -> None:
        with self._lock:
            self.release_all()
            self.drive_scheme = "arrows" if scheme == "arrows" else "wasd"
            self._log(f"[ETS2] Drive keys: {self.drive_scheme.upper()}")

    def _send_scancode(self, key_name: str, pressed: bool) -> None:
        entry = SCAN_CODES.get(key_name.lower())
        if not entry:
            return
        scancode, extended = entry
        if not IS_WINDOWS:
            return
        flags = KEYEVENTF_SCANCODE
        if extended:
            flags |= KEYEVENTF_EXTENDEDKEY
        if not pressed:
            flags |= KEYEVENTF_KEYUP
        inp = INPUT(
            type=INPUT_KEYBOARD,
            ki=KEYBDINPUT(wVk=0, wScan=scancode, dwFlags=flags, time=0, dwExtraInfo=None),
        )
        _send_input(1, ctypes.byref(inp), ctypes.sizeof(INPUT))

    def _set_key_state(self, key_name: str, pressed: bool) -> None:
        if pressed and key_name not in self._held_keys:
            self._held_keys.add(key_name)
            self._send_scancode(key_name, True)
        elif not pressed and key_name in self._held_keys:
            self._held_keys.discard(key_name)
            self._send_scancode(key_name, False)

    def _drive_key(self, role: str) -> str:
        if self.drive_scheme == "arrows":
            return {"gas": "up", "brake": "down", "steer_left": "left", "steer_right": "right"}[role]
        return {"gas": "w", "brake": "s", "steer_left": "a", "steer_right": "d"}[role]

    def set_steering(self, value: float) -> None:
        val = max(-1.0, min(1.0, float(value)))
        with self._lock:
            self._steer_val = val
            if self.mode == "xbox360" and self._xbox_pad is not None:
                self._xbox_pad.left_joystick_float(x_value_float=val, y_value_float=0.0)
                self._xbox_pad.update()
                return
            deadzone = 0.14
            self._set_key_state(self._drive_key("steer_left"), val < -deadzone)
            self._set_key_state(self._drive_key("steer_right"), val > deadzone)

    def set_pedal(self, pedal: str, value: float) -> None:
        val = max(0.0, min(1.0, float(value)))
        with self._lock:
            if pedal == "gas":
                self._gas_val = val
            else:
                self._brake_val = val
            if self.mode == "xbox360" and self._xbox_pad is not None:
                if pedal == "gas":
                    self._xbox_pad.right_trigger_float(val)
                else:
                    self._xbox_pad.left_trigger_float(val)
                self._xbox_pad.update()
                return
            self._set_key_state(self._drive_key(pedal), val > 0.1)

    def set_button(self, name: str, pressed: bool) -> bool:
        btn = name.lower().strip()
        if btn in ("gas", "brake"):
            self.set_pedal(btn, 1.0 if pressed else 0.0)
            return True
        with self._lock:
            key_name = self.keymap.get(btn)
            if not key_name:
                return False
            self._set_key_state(key_name, pressed)
            return True

    def tap_button(self, name: str) -> bool:
        btn = name.lower().strip()
        key_name = self.keymap.get(btn)
        if not key_name:
            return False
        with self._lock:
            self._send_scancode(key_name, True)
            time.sleep(0.03)
            self._send_scancode(key_name, False)
        return True

    def release_all(self) -> None:
        for k in list(self._held_keys):
            self._send_scancode(k, False)
        self._held_keys.clear()
        self._steer_val = 0.0
        self._gas_val = 0.0
        self._brake_val = 0.0
        if self._xbox_pad is not None:
            self._xbox_pad.reset()
            self._xbox_pad.update()


class Ets2Dispatcher:
    def __init__(
        self,
        driver: Ets2InputDriver,
        pin: str = "",
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.driver = driver
        self.pin = pin.strip()
        self._log = logger or (lambda msg: None)

    def check_pin(self, supplied: str) -> bool:
        return (not self.pin) or (supplied.strip() == self.pin)

    def execute(self, payload: dict[str, Any], source: str = "Wi-Fi") -> tuple[bool, str]:
        cmd = str(payload.get("cmd", "")).lower().strip()
        if cmd == "steer":
            self.driver.set_steering(float(payload.get("value", 0.0)))
            return True, "ok"
        if cmd == "pedal":
            which = str(payload.get("which", "gas")).lower()
            if which not in ("gas", "brake"):
                return False, f"Unknown pedal: {which}"
            self.driver.set_pedal(which, float(payload.get("value", 0.0)))
            return True, "ok"
        if cmd == "btn":
            name = str(payload.get("name", ""))
            down = bool(payload.get("down", False))
            ok = self.driver.set_button(name, down)
            if ok and down:
                self._log(f"[{source}] ETS2 {name.upper()} ON")
            return ok, "ok" if ok else f"Unknown button: {name}"
        if cmd == "tap":
            name = str(payload.get("name", ""))
            ok = self.driver.tap_button(name)
            if ok:
                self._log(f"[{source}] ETS2 {name.upper()}")
            return ok, "ok" if ok else f"Unknown button: {name}"
        if cmd == "release_all":
            self.driver.release_all()
            return True, "ok"
        return False, f"Unknown command: {cmd}"


# ---------------------------------------------------------------------------
# Web Cockpit HTML (Served over Wi-Fi or USB adb reverse port 8765)
# ---------------------------------------------------------------------------

ETS2_COCKPIT_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
<title>ETS2 Cab Interior - WinController</title>
<style>
  :root { --bg:#0a0d12; --panel:#121824; --panel-2:#1e293b; --amber:#f59e0b; --green:#22c55e; --red:#ef4444; --text:#f8fafc; --muted:#94a3b8; --border:rgba(255,255,255,0.1); }
  * { box-sizing:border-box; user-select:none; -webkit-user-select:none; touch-action:none; }
  html, body { margin:0; padding:0; width:100%; height:100%; overflow:hidden; background:var(--bg); color:var(--text); font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; }
  .cockpit { display:flex; flex-direction:column; width:100vw; height:100dvh; padding:8px 12px; gap:8px; }
  .top { display:flex; align-items:center; justify-content:space-between; background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:6px 12px; }
  .title { font-weight:800; font-size:13px; color:var(--amber); }
  .pill { font-size:11px; padding:3px 9px; border-radius:999px; background:rgba(34,197,94,0.18); color:var(--green); font-weight:700; }
  .mini { padding:5px 10px; border-radius:8px; border:1px solid var(--border); background:var(--panel-2); color:var(--text); font-size:11px; font-weight:700; }
  .main { flex:1; display:grid; grid-template-columns:1.25fr 1.25fr 0.95fr; gap:10px; min-height:0; }
  .box { background:var(--panel); border:1px solid var(--border); border-radius:16px; padding:10px; display:flex; flex-direction:column; justify-content:space-between; }
  .wheel-wrap { flex:1; display:flex; align-items:center; justify-content:center; }
  #wheel { width:168px; height:168px; border-radius:50%; border:18px solid #181c22; box-shadow:inset 0 0 0 3px #d97706, 0 8px 20px rgba(0,0,0,0.6); position:relative; display:flex; align-items:center; justify-content:center; }
  #wheel::before { content:""; position:absolute; top:-18px; width:14px; height:18px; background:#ef4444; }
  .hub { width:56px; height:56px; border-radius:50%; background:radial-gradient(#334155,#0f172a); border:2px solid var(--amber); display:flex; align-items:center; justify-content:center; font-size:10px; font-weight:800; }
  .grid { display:grid; grid-template-columns:repeat(3,1fr); gap:6px; flex:1; }
  .sw { border-radius:10px; border:1px solid var(--border); background:var(--panel-2); color:var(--text); font-weight:700; font-size:11px; display:flex; align-items:center; justify-content:center; text-align:center; }
  .sw.green { background:#14532d; } .sw.red { background:#7f1d1d; } .sw.amber { background:#78350f; }
  .pedals { flex:1; display:grid; grid-template-columns:1fr 1fr; gap:8px; margin-top:6px; }
  .pedal { border-radius:14px; border:2px solid var(--border); display:flex; flex-direction:column; align-items:center; justify-content:flex-end; padding-bottom:14px; font-weight:900; font-size:14px; background:linear-gradient(180deg,#475569,#1e293b); }
  .pedal-brake { border-color:var(--red); } .pedal-gas { border-color:var(--green); }
</style>
</head>
<body>
<div class="cockpit">
  <div class="top">
    <div class="title">ETS2 CAB INTERIOR</div>
    <div style="display:flex;gap:6px;align-items:center;">
      <span id="status" class="pill">Connected</span>
      <button class="mini" data-tap="pause">ESC</button>
    </div>
  </div>
  <div class="main">
    <div class="box">
      <div class="wheel-wrap"><div id="wheel"><div class="hub" data-hold="horn">HORN</div></div></div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;height:40px;">
        <div class="sw" data-tap="blinker_left">&#9664; L</div>
        <div class="sw red" data-tap="hazards">HAZ</div>
        <div class="sw" data-tap="blinker_right">R &#9654;</div>
      </div>
    </div>
    <div class="box">
      <div class="grid">
        <div class="sw green" data-tap="engine">ENGINE</div>
        <div class="sw red" data-tap="handbrake">P-BRAKE</div>
        <div class="sw" data-tap="cruise">CRUISE</div>
        <div class="sw" data-tap="lights">LIGHTS</div>
        <div class="sw" data-tap="highbeam">HI-BEAM</div>
        <div class="sw" data-tap="wipers">WIPERS</div>
        <div class="sw amber" data-hold="airhorn">AIR HORN</div>
        <div class="sw" data-hold="eng_brake">RETARDER</div>
        <div class="sw" data-tap="trailer">TRAILER</div>
        <div class="sw" data-tap="cam_cabin">CABIN 1</div>
        <div class="sw" data-tap="cam_chase">CHASE 2</div>
        <div class="sw" data-tap="map">MAP</div>
      </div>
    </div>
    <div class="box">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:6px;height:40px;">
        <div class="sw" data-tap="shift_down">GEAR -</div>
        <div class="sw" data-tap="shift_up">GEAR +</div>
      </div>
      <div class="pedals">
        <div class="pedal pedal-brake" data-hold="brake">BRAKE</div>
        <div class="pedal pedal-gas" data-hold="gas">GAS</div>
      </div>
    </div>
  </div>
</div>
<script>
  const pin = localStorage.getItem("wc_pin") || "";
  function send(p){ fetch("/api/ets2",{method:"POST",headers:{"Content-Type":"application/json","X-Pin":pin},body:JSON.stringify(p),keepalive:true}).catch(()=>{}); }
  document.querySelectorAll("[data-tap]").forEach(el=>el.addEventListener("touchstart",e=>{e.preventDefault();send({cmd:"tap",name:el.dataset.tap});},{passive:false}));
  document.querySelectorAll("[data-hold]").forEach(el=>{
    el.addEventListener("touchstart",e=>{e.preventDefault();send({cmd:"btn",name:el.dataset.hold,down:true});},{passive:false});
    const up=e=>{e.preventDefault();send({cmd:"btn",name:el.dataset.hold,down:false});};
    el.addEventListener("touchend",up,{passive:false}); el.addEventListener("touchcancel",up,{passive:false});
  });
  const wheel=document.getElementById("wheel"); let startX=null,val=0;
  wheel.addEventListener("touchstart",e=>{if(e.target.dataset.hold)return;e.preventDefault();startX=e.touches[0].clientX;},{passive:false});
  wheel.addEventListener("touchmove",e=>{if(startX===null)return;e.preventDefault();val=Math.max(-1,Math.min(1,(e.touches[0].clientX-startX)/85));wheel.style.transform=`rotate(${val*200}deg)`;send({cmd:"steer",value:val});},{passive:false});
  const reset=()=>{startX=null;val=0;wheel.style.transform="rotate(0deg)";send({cmd:"steer",value:0});};
  wheel.addEventListener("touchend",reset); wheel.addEventListener("touchcancel",reset);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Wi-Fi HTTP + UDP Server
# ---------------------------------------------------------------------------


def get_local_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


class WifiEts2Server:
    def __init__(
        self,
        dispatcher: Ets2Dispatcher,
        http_port: int = 8765,
        udp_port: int = 8766,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.dispatcher = dispatcher
        self.http_port = http_port
        self.udp_port = udp_port
        self._log = logger or (lambda msg: None)
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._udp_sock: Optional[socket.socket] = None
        self._udp_running = False

    def start(self) -> tuple[bool, str]:
        if self._httpd is not None:
            return True, f"http://{get_local_ip()}:{self.http_port} (UDP:{self.udp_port})"
        dispatcher = self.dispatcher

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, data: dict[str, Any]) -> None:
                body = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                if self.path in ("/", "/index.html"):
                    body = ETS2_COCKPIT_HTML.encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                elif self.path == "/api/ping":
                    self._send_json(HTTPStatus.OK, {"ok": True, "app": "WinController-ETS2", "pin_required": bool(dispatcher.pin)})
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False})

            def do_POST(self) -> None:  # noqa: N802
                if self.path not in ("/api/ets2", "/api/cmd"):
                    self._send_json(HTTPStatus.NOT_FOUND, {"ok": False})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(min(length, 16384))
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False})
                    return
                supplied = self.headers.get("X-Pin") or str(payload.get("pin", ""))
                if not dispatcher.check_pin(supplied):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "Invalid PIN"})
                    return
                ok, msg = dispatcher.execute(payload, source="Wi-Fi")
                self._send_json(HTTPStatus.OK if ok else HTTPStatus.BAD_REQUEST, {"ok": ok, "message": msg})

        try:
            self._httpd = ThreadingHTTPServer(("0.0.0.0", self.http_port), Handler)
            threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        except OSError as exc:
            return False, f"HTTP failed: {exc}"

        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("0.0.0.0", self.udp_port))
            sock.settimeout(1.0)
            self._udp_sock = sock
            self._udp_running = True
            threading.Thread(target=self._udp_loop, daemon=True).start()
        except OSError as exc:
            self._log(f"[Wi-Fi UDP] Bind error: {exc}")

        info = f"http://{get_local_ip()}:{self.http_port} (UDP:{self.udp_port})"
        self._log(f"[Wi-Fi] Listening at {info}")
        return True, info

    def _udp_loop(self) -> None:
        assert self._udp_sock is not None
        while self._udp_running:
            try:
                data, _ = self._udp_sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                payload = json.loads(data.decode("utf-8"))
                if self.dispatcher.check_pin(str(payload.get("pin", ""))):
                    self.dispatcher.execute(payload, source="Wi-Fi UDP")
            except Exception:
                continue

    def stop(self) -> None:
        self._udp_running = False
        if self._udp_sock is not None:
            try:
                self._udp_sock.close()
            except OSError:
                pass
            self._udp_sock = None
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None


# ---------------------------------------------------------------------------
# USB Cable Zero-Lag TCP Server (Port 8767 + ADB Reverse helper)
# ---------------------------------------------------------------------------


def find_adb_executable() -> Optional[str]:
    found = shutil.which("adb")
    if found:
        return found
    if IS_WINDOWS:
        local = os.environ.get("LOCALAPPDATA", "")
        candidate = os.path.join(local, "Android", "Sdk", "platform-tools", "adb.exe")
        if os.path.isfile(candidate):
            return candidate
    return None


def setup_adb_usb_bridge(tcp_port: int = 8767, http_port: int = 8765) -> tuple[bool, str]:
    adb = find_adb_executable()
    if not adb:
        return False, "adb.exe not found (install Android Platform-Tools or open Android Studio)"
    try:
        r1 = subprocess.run([adb, "reverse", f"tcp:{tcp_port}", f"tcp:{tcp_port}"], capture_output=True, text=True, timeout=6)
        subprocess.run([adb, "reverse", f"tcp:{http_port}", f"tcp:{http_port}"], capture_output=True, text=True, timeout=6)
        if r1.returncode == 0:
            return True, f"USB ADB Bridge Active (port {tcp_port})"
        err = (r1.stderr or r1.stdout or "No USB device detected").strip()
        return False, f"ADB error: {err}"
    except Exception as exc:
        return False, f"ADB failed: {exc}"


class UsbTcpServer:
    """Zero-lag persistent TCP_NODELAY server for Android USB cable mode (via adb reverse)."""

    def __init__(
        self,
        dispatcher: Ets2Dispatcher,
        port: int = 8767,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.dispatcher = dispatcher
        self.port = port
        self._log = logger or (lambda msg: None)
        self._sock: Optional[socket.socket] = None
        self._running = False

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, f"USB TCP Port {self.port}"
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.port))
            sock.listen(2)
            sock.settimeout(1.0)
        except OSError as exc:
            return False, f"USB TCP bind failed: {exc}"

        self._sock = sock
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        info = f"USB TCP Port {self.port} (ADB Reverse)"
        self._log(f"[USB] Listening on {info}")
        return True, info

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while self._running:
            try:
                client, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            self._log(f"[USB] Android connected: {addr}")
            threading.Thread(target=self._handle_client, args=(client, addr), daemon=True).start()

    def _handle_client(self, client: socket.socket, addr: Any) -> None:
        buf = ""
        try:
            while self._running:
                chunk = client.recv(2048)
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="ignore")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        payload = json.loads(line)
                        self.dispatcher.execute(payload, source="USB")
                    except json.JSONDecodeError:
                        continue
        except OSError:
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
            self.dispatcher.driver.release_all()
            self._log(f"[USB] Disconnected: {addr}")

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# ---------------------------------------------------------------------------
# Bluetooth RFCOMM Server
# ---------------------------------------------------------------------------


class BluetoothEts2Server:
    def __init__(
        self,
        dispatcher: Ets2Dispatcher,
        channel: int = 4,
        logger: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.dispatcher = dispatcher
        self.channel = channel
        self._log = logger or (lambda msg: None)
        self._sock: Optional[socket.socket] = None
        self._running = False

    def start(self) -> tuple[bool, str]:
        if self._running:
            return True, f"RFCOMM Channel {self.channel}"
        if not hasattr(socket, "AF_BLUETOOTH"):
            return False, "Bluetooth sockets unavailable in this Python build"
        try:
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.bind((socket.BDADDR_ANY, self.channel))
            sock.listen(1)
            sock.settimeout(1.0)
        except OSError as exc:
            return False, f"Turn ON PC Bluetooth: {exc}"

        self._sock = sock
        self._running = True
        threading.Thread(target=self._accept_loop, daemon=True).start()
        info = f"RFCOMM Channel {self.channel}"
        self._log(f"[Bluetooth] Listening on {info}")
        return True, info

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while self._running:
            try:
                client, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            self._log(f"[Bluetooth] Connected: {addr}")
            buf = ""
            try:
                while self._running:
                    chunk = client.recv(1024)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="ignore")
                    while "\n" in buf:
                        line, buf = buf.split("\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            self.dispatcher.execute(json.loads(line), source="Bluetooth")
                        except json.JSONDecodeError:
                            continue
            except OSError:
                pass
            finally:
                try:
                    client.close()
                except OSError:
                    pass
                self.dispatcher.driver.release_all()
                self._log(f"[Bluetooth] Disconnected: {addr}")

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None


# ---------------------------------------------------------------------------
# Desktop GUI (Tkinter)
# ---------------------------------------------------------------------------


def launch_gui(
    driver: Ets2InputDriver,
    wifi: WifiEts2Server,
    usb: UsbTcpServer,
    bt: BluetoothEts2Server,
    pin: str,
    log_queue: list[str],
) -> None:
    import tkinter as tk
    from tkinter import scrolledtext

    root = tk.Tk()
    root.title("WinController - ETS2 Realistic Cab (USB + Wi-Fi + Bluetooth)")
    root.geometry("630x550")
    root.configure(bg="#0a0d12")

    card = "#121824"
    tk.Label(
        root,
        text="Euro Truck Simulator 2 Controller (USB + Wi-Fi + Bluetooth)",
        font=("Segoe UI", 13, "bold"),
        bg="#0a0d12",
        fg="#f59e0b",
    ).pack(pady=(12, 2))

    info = tk.Frame(root, bg=card, padx=14, pady=10)
    info.pack(fill="x", padx=16, pady=4)

    usb_var = tk.StringVar(value="USB      : Starting...")
    wifi_var = tk.StringVar(value="Wi-Fi    : Starting...")
    bt_var = tk.StringVar(value="Bluetooth: Starting...")
    pin_var = tk.StringVar(value=f"PIN: {pin if pin else 'Disabled'}   |   Driver: Keyboard (ScanCode)")

    tk.Label(info, textvariable=usb_var, font=("Consolas", 10, "bold"), bg=card, fg="#a855f7", anchor="w").pack(fill="x")
    tk.Label(info, textvariable=wifi_var, font=("Consolas", 10, "bold"), bg=card, fg="#22c55e", anchor="w").pack(fill="x", pady=(2, 0))
    tk.Label(info, textvariable=bt_var, font=("Consolas", 10), bg=card, fg="#38bdf8", anchor="w").pack(fill="x", pady=(2, 0))
    tk.Label(info, textvariable=pin_var, font=("Consolas", 10, "bold"), bg=card, fg="#facc15", anchor="w").pack(fill="x", pady=(3, 0))

    ctrl_row = tk.Frame(root, bg="#0a0d12")
    ctrl_row.pack(fill="x", padx=16, pady=8)

    def bridge_usb() -> None:
        ok, msg = setup_adb_usb_bridge(usb.port, wifi.http_port)
        usb_var.set(f"USB      : {msg}")
        log_queue.append(f"[{datetime.now().strftime('%H:%M:%S')}] [USB ADB] {msg}")

    def switch_driver() -> None:
        target = "xbox360" if driver.mode == "keyboard" else "keyboard"
        ok, msg = driver.set_mode(target)
        pin_var.set(f"PIN: {pin if pin else 'Disabled'}   |   Driver: {msg}")
        if ok:
            drv_btn.config(text="Mode: Xbox 360 Analog" if driver.mode == "xbox360" else "Mode: Keyboard")

    def switch_keys() -> None:
        nxt = "arrows" if driver.drive_scheme == "wasd" else "wasd"
        driver.set_drive_scheme(nxt)
        key_btn.config(text=f"Drive Keys: {driver.drive_scheme.upper()}")

    tk.Button(ctrl_row, text="Enable USB Cable (ADB)", command=bridge_usb, bg="#7e22ce", fg="white", relief="flat", padx=10, pady=6).pack(
        side="left", padx=(0, 6)
    )
    drv_btn = tk.Button(ctrl_row, text="Mode: Keyboard", command=switch_driver, bg="#d97706", fg="white", relief="flat", padx=10, pady=6)
    drv_btn.pack(side="left", padx=(0, 6))
    key_btn = tk.Button(ctrl_row, text="Drive Keys: WASD", command=switch_keys, bg="#2563eb", fg="white", relief="flat", padx=10, pady=6)
    key_btn.pack(side="left")

    log_box = scrolledtext.ScrolledText(root, height=13, bg="#020617", fg="#e2e8f0", font=("Consolas", 9), relief="flat")
    log_box.pack(fill="both", expand=True, padx=16, pady=(4, 12))

    ok_u, msg_u = usb.start()
    usb_var.set(f"USB      : {msg_u}" if ok_u else f"USB Error: {msg_u}")
    ok_w, msg_w = wifi.start()
    wifi_var.set(f"Wi-Fi    : {msg_w}" if ok_w else f"Wi-Fi Error: {msg_w}")
    ok_b, msg_b = bt.start()
    bt_var.set(f"Bluetooth: {msg_b}")

    def pump() -> None:
        while log_queue:
            log_box.insert(tk.END, log_queue.pop(0) + "\n")
            log_box.see(tk.END)
        root.after(150, pump)

    pump()

    def on_close() -> None:
        driver.release_all()
        usb.stop()
        wifi.stop()
        bt.stop()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="WinController - ETS2 (USB + Wi-Fi + Bluetooth)")
    parser.add_argument("--port", type=int, default=8765, help="Wi-Fi HTTP port")
    parser.add_argument("--udp-port", type=int, default=8766, help="Wi-Fi UDP port")
    parser.add_argument("--usb-port", type=int, default=8767, help="USB TCP port (ADB Reverse)")
    parser.add_argument("--bt-channel", type=int, default=4, help="Bluetooth RFCOMM channel")
    parser.add_argument("--pin", type=str, default=None, help="4-digit PIN ('' to disable)")
    parser.add_argument("--headless", action="store_true", help="Run without GUI")
    args = parser.parse_args()

    pin = f"{random.randint(1000, 9999)}" if args.pin is None else args.pin
    log_queue: list[str] = []

    def log(msg: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        log_queue.append(line)
        print(line, flush=True)

    driver = Ets2InputDriver(logger=log)
    dispatcher = Ets2Dispatcher(driver=driver, pin=pin, logger=log)
    wifi = WifiEts2Server(dispatcher=dispatcher, http_port=args.port, udp_port=args.udp_port, logger=log)
    usb = UsbTcpServer(dispatcher=dispatcher, port=args.usb_port, logger=log)
    bt = BluetoothEts2Server(dispatcher=dispatcher, channel=args.bt_channel, logger=log)

    if args.headless:
        ok_u, msg_u = usb.start()
        ok_w, msg_w = wifi.start()
        ok_b, msg_b = bt.start()
        print(f"USB       : {msg_u} ({'ON' if ok_u else 'OFF'})")
        print(f"Wi-Fi     : {msg_w} ({'ON' if ok_w else 'OFF'})")
        print(f"Bluetooth : {msg_b} ({'ON' if ok_b else 'OFF'})")
        print(f"PIN       : {pin if pin else 'Disabled'}")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            driver.release_all()
            usb.stop()
            wifi.stop()
            bt.stop()
        return

    try:
        launch_gui(driver, wifi, usb, bt, pin, log_queue)
    except Exception as exc:
        log(f"GUI unavailable ({exc}); running headless.")
        usb.start()
        wifi.start()
        bt.start()
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            driver.release_all()
            usb.stop()
            wifi.stop()
            bt.stop()


if __name__ == "__main__":
    main()
