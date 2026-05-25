#!/usr/bin/env python3
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import termios
import time
from dataclasses import dataclass
from pathlib import Path


USB_VID = 0x340E
USB_PID = 0x8002
USB_IFACE = 1
USB_EP_OUT = 0x02

ACPI_CALL_PATH = "/proc/acpi/call"
WMBA_MAGIC = 0x4C445942
DEFAULT_WMBA_METHODS = (
    r"\_SB_.AMW0.WMBA",
    r"\_SB.AMW0.WMBA",
    r"\AMW0.WMBA",
)
WMBA_PORT = 0x300

EC_ADDR_SYSTEM_MODE = 0x40
EC_ADDR_FAN_FULL = 0x41
EC_ADDR_FAN_CPU_MAX = 0x06
EC_ADDR_FAN_GPU_MAX = 0x07
EC_ADDR_FAN_CPU = 0x08
EC_ADDR_FAN_GPU = 0x09
EC_ADDR_LIGHT = 0x5E
EC_ADDR_USB_CHARGE = 0x4E
EC_ADDR_GPU_MODE = 0xC0
EC_ADDR_GBOX_LIGHT = 0x64
EC_ADDR_GBOX_CHARGE_A = 0x65
EC_ADDR_GBOX_CHARGE_B = 0x66
EC_ADDR_GBOX_TURBO = 0x67
EC_ADDR_GBOX_POWER = 0x68
EC_ADDR_GBOX_CUSTOM_MODE = 0x69
EC_ADDR_GBOX_CUSTOM_LEVEL = 0x6A

BIT_KEYBOARD = 0x01
BIT_BACKSTRIP = 0x02
BIT_LIGHT_PAGE = 0x80

MODES = {
    "quiet": 0,
    "office": 0,
    "balanced": 1,
    "performance": 1,
    "gaming": 2,
    "game": 2,
}
MODE_NAMES = {
    0: "quiet/office",
    1: "balanced/performance",
    2: "gaming",
}
FAN_USB_PARAMS = {
    "quiet": 0,
    "office": 0,
    "balanced": 1,
    "performance": 1,
    "gaming": 2,
    "game": 2,
    "full": 3,
    "off": 4,
}
BACKLIGHT_COMMAND = {
    "off": 0,
    "always": 1,
    "breath": 2,
    "rythm": 3,
    "rhythm": 3,
    "jump": 4,
    "round": 5,
    "cover": 6,
    "slice": 7,
    "balance": 8,
    "game": 9,
    "raw_backlight": 15,
}

BATTERY_KB_BRIGHTNESS = int(round(255 * 0.15))
AC_KB_BRIGHTNESS = 255


def owner_home() -> Path:
    if os.environ.get("HOME") and os.environ["HOME"] != "/root":
        return Path(os.environ["HOME"]).expanduser()
    try:
        import pwd

        user = os.environ.get("SUDO_USER") or os.environ.get("USER") or "gaurish"
        if user != "root":
            return Path(pwd.getpwnam(user).pw_dir)
    except Exception:
        pass
    return Path.home()


OWNER_HOME = owner_home()
STATE_FILE = Path(os.environ.get("LAPTOPFUNCTIONS_STATE", OWNER_HOME / ".local/state/laptopfunctions/state.json")).expanduser()
LEGACY_ALPHA_STATE = OWNER_HOME / ".local/state/wallchange/alpha_state.json"
LEGACY_ALPHA_STATE_OLD = OWNER_HOME / ".config/alpha_state.json"


def clamp_u8(value: int, name: str) -> int:
    if not 0 <= int(value) <= 255:
        raise ValueError(f"{name} must be 0..255")
    return int(value)


def state_candidates() -> tuple[Path, ...]:
    return (STATE_FILE, LEGACY_ALPHA_STATE, LEGACY_ALPHA_STATE_OLD)


def load_state() -> dict | None:
    for candidate in state_candidates():
        if not candidate.exists():
            continue
        try:
            return json.loads(candidate.read_text(encoding="utf-8"))
        except Exception:
            pass
    return None


def save_state(
    r: int,
    g: int,
    b: int,
    kb_brightness: int,
    strip_brightness: int | None,
    mode: str,
    speed: int,
    target: str,
    keyboard_rgb: tuple[int, int, int] | None = None,
    backstrip_rgb: tuple[int, int, int] | None = None,
) -> None:
    state = {
        "r": r,
        "g": g,
        "b": b,
        "kb_brightness": kb_brightness,
        "strip_brightness": strip_brightness,
        "mode": mode,
        "speed": speed,
        "target": target,
    }
    if keyboard_rgb is not None:
        state["keyboard_rgb"] = list(keyboard_rgb)
    if backstrip_rgb is not None:
        state["backstrip_rgb"] = list(backstrip_rgb)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state), encoding="utf-8")


def get_saved_rgb_triplet(state: dict, key: str) -> tuple[int, int, int]:
    value = state.get(key)
    if isinstance(value, list) and len(value) == 3:
        return (
            clamp_u8(int(value[0]), f"{key}[0]"),
            clamp_u8(int(value[1]), f"{key}[1]"),
            clamp_u8(int(value[2]), f"{key}[2]"),
        )
    return (
        clamp_u8(int(state["r"]), "r"),
        clamp_u8(int(state["g"]), "g"),
        clamp_u8(int(state["b"]), "b"),
    )


def parse_acpi_int(reply: str) -> int:
    if not reply:
        raise RuntimeError("empty ACPI reply")
    if "Error" in reply or "AE_" in reply:
        raise RuntimeError(reply)
    m = re.search(r"0x([0-9a-fA-F]+)", reply)
    if m:
        return int(m.group(1), 16)
    m = re.search(r"\b(\d+)\b", reply)
    if m:
        return int(m.group(1), 10)
    raise RuntimeError(f"unparsed ACPI reply: {reply}")


def buf_literal(data: bytes) -> str:
    return ",".join(f"0x{b:02X}" for b in data)


@dataclass
class Wmba:
    method_path: str
    port: int

    def _call_raw(self, expr: str) -> str:
        with open(ACPI_CALL_PATH, "w", encoding="ascii") as f:
            f.write(expr)
        with open(ACPI_CALL_PATH, "r", encoding="ascii") as f:
            return f.read().strip()

    def call(self, method_id: int, payload: bytes) -> int:
        expr = f"{self.method_path} 0 {method_id} {{{buf_literal(payload)}}}"
        return parse_acpi_int(self._call_raw(expr))

    def probe(self) -> None:
        payload = struct.pack("<II", WMBA_MAGIC, 0x01) + (b"\x00" * 16)
        ret = self.call(1, payload)
        if ret != 1:
            raise RuntimeError(f"probe failed: expected 1, got 0x{ret:X}")

    def memio(self, rw: int, index: int, value: int = 0) -> int:
        payload = struct.pack(
            "<IQBBBBQ",
            WMBA_MAGIC,
            self.port & 0xFFFFFFFFFFFFFFFF,
            1,
            rw & 0xFF,
            8,
            index & 0xFF,
            value & 0xFFFFFFFFFFFFFFFF,
        )
        return self.call(2, payload)

    def io_write(self, index: int, value: int) -> None:
        self.memio(rw=1, index=index, value=value)

    def io_read(self, index: int) -> int:
        return self.memio(rw=0, index=index, value=0) & 0xFF

    def ec_read(self, addr: int) -> int:
        self.io_write(0x94, 0x00)
        self.io_write(0x92, 0x01)
        self.io_write(0x90, 0x00)
        self.io_write(0x91, addr & 0xFF)
        self.io_write(0x93, 0xA0)
        return self.io_read(0xA0)

    def ec_write(self, addr: int, value: int) -> None:
        self.io_write(0x94, 0x00)
        self.io_write(0x91, 0x00)
        self.io_write(0x92, 0x00)
        self.io_write(0x92, 0x01)
        self.io_write(0x90, 0x00)
        self.io_write(0x91, addr & 0xFF)
        self.io_write(0xA0, value & 0xFF)
        self.io_write(0x93, 0xA1)


def find_wmba(path_arg: str | None = None, port: int = WMBA_PORT) -> Wmba:
    ensure_acpi_access()
    candidates = (path_arg,) if path_arg else DEFAULT_WMBA_METHODS
    errors: list[str] = []
    for path in candidates:
        wmba = Wmba(method_path=path, port=port)
        try:
            wmba.probe()
            return wmba
        except Exception as exc:
            errors.append(f"{path}: {exc}")
    raise RuntimeError("no working WMBA method path (" + "; ".join(errors) + ")")


def ensure_acpi_access() -> None:
    if not os.path.exists(ACPI_CALL_PATH):
        raise RuntimeError("missing /proc/acpi/call; run once: sudo laptopfunctions install")
    if not os.access(ACPI_CALL_PATH, os.R_OK | os.W_OK):
        raise RuntimeError(
            f"{ACPI_CALL_PATH} not writable by this user; run once: sudo laptopfunctions install, then relogin if needed"
        )


def mode_label(value: int) -> str:
    return MODE_NAMES.get(value, f"unknown({value})")


def detect_serialiouart1_tty() -> str | None:
    for tty_path in sorted(glob.glob("/sys/class/tty/ttyS*")):
        uid_path = os.path.join(tty_path, "device", "firmware_node", "uid")
        try:
            uid = Path(uid_path).read_text(encoding="ascii", errors="ignore").strip()
        except OSError:
            continue
        if uid.lower() == "serialiouart1":
            return "/dev/" + os.path.basename(tty_path)
    return None


def ensure_rw(path: str, label: str) -> None:
    if not os.path.exists(path):
        raise RuntimeError(f"missing {label}: {path}")
    if not os.access(path, os.R_OK | os.W_OK):
        raise RuntimeError(f"{label} not readable/writable: {path}; run sudo laptopfunctions install")


def build_keyboard_packet(r: int, g: int, b: int, brightness: int) -> bytes:
    payload = bytes([0x00, 0x11, 0x00, 0x00, 0x00, 0x00, 0x00, r & 0xFF, g & 0xFF, b & 0xFF, brightness & 0xFF])
    return payload + bytes([sum(payload) & 0xFF])


def usb_device():
    try:
        import usb.core
        import usb.util
    except Exception as exc:
        raise RuntimeError(f"pyusb required: {exc}")

    dev = usb.core.find(idVendor=USB_VID, idProduct=USB_PID)
    if dev is None:
        raise RuntimeError(f"USB device not found: {USB_VID:04x}:{USB_PID:04x}")
    try:
        dev.set_configuration()
    except usb.core.USBError as exc:
        if getattr(exc, "errno", None) != 16:
            raise
    return dev, usb.util


def write_usb(packet: bytes, timeout: int = 3000) -> int:
    dev, usb_util = usb_device()
    detached = False
    try:
        if dev.is_kernel_driver_active(USB_IFACE):
            dev.detach_kernel_driver(USB_IFACE)
            detached = True
    except Exception:
        pass
    try:
        usb_util.claim_interface(dev, USB_IFACE)
        written = dev.write(USB_EP_OUT, packet, timeout=timeout)
        time.sleep(0.05)
        return int(written)
    finally:
        try:
            usb_util.release_interface(dev, USB_IFACE)
        except Exception:
            pass
        if detached:
            try:
                dev.attach_kernel_driver(USB_IFACE)
            except Exception:
                pass


def send_keyboard(r: int, g: int, b: int, brightness: int) -> None:
    write_usb(build_keyboard_packet(r, g, b, brightness))


def byd_cmd_byte(command: int, params: int) -> int:
    return ((command & 0x0F) << 4) | (params & 0x0F)


def build_fan_packet(mode: str) -> bytes:
    packet = bytearray(64)
    packet[0] = 0x06
    packet[1] = byd_cmd_byte(4, FAN_USB_PARAMS[mode])
    packet[63] = sum(packet[1:63]) & 0xFF
    return bytes(packet)


def send_usb_fan(mode: str) -> int:
    return write_usb(build_fan_packet(mode))


def parse_audio_bytes(spec: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    if len(parts) != 4:
        raise ValueError("audio must be 4 comma-separated bytes")
    return tuple(clamp_u8(int(p, 0), f"audio[{i}]") for i, p in enumerate(parts))  # type: ignore[return-value]


def build_backstrip_packet(command: int, r: int, g: int, b: int, speed: int, level_raw: int, audio4: tuple[int, int, int, int]) -> bytes:
    packet = bytearray(17)
    packet[0] = 0x34
    packet[1] = 0x0E
    packet[2] = command & 0xFF
    packet[3] = r & 0xFF
    packet[5] = g & 0xFF
    packet[7] = b & 0xFF
    packet[9] = speed & 0xFF
    packet[10] = level_raw & 0xFF
    if command in (3, 4, 5, 6):
        packet[12], packet[13], packet[14], packet[15] = audio4
    return bytes(packet)


def write_serial_packet(tty_dev: str, packet: bytes) -> None:
    fd = os.open(tty_dev, os.O_RDWR | os.O_NOCTTY | os.O_SYNC)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[3] = 0
        attrs[2] &= ~(termios.PARENB | termios.CSTOPB | termios.CSIZE | getattr(termios, "CRTSCTS", 0))
        attrs[2] |= termios.CS8 | termios.CREAD | termios.CLOCAL
        attrs[4] = termios.B115200
        attrs[5] = termios.B115200
        attrs[6][termios.VMIN] = 0
        attrs[6][termios.VTIME] = 5
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        os.write(fd, packet)
        termios.tcdrain(fd)
    finally:
        os.close(fd)


def set_backstrip(
    on: bool,
    r: int,
    g: int,
    b: int,
    mode: str,
    speed: int,
    brightness_percent: int,
    raw_level: int | None,
    audio: str,
    tty_override: str | None,
    wmba_path: str | None = None,
    wmba_port: int = WMBA_PORT,
    page: str = "keep",
    print_packet: bool = False,
) -> None:
    wmba = find_wmba(wmba_path, wmba_port)
    before = wmba.ec_read(EC_ADDR_LIGHT) & 0xFF
    light1 = before & BIT_KEYBOARD
    light_page = before & BIT_LIGHT_PAGE
    if page == "on":
        light_page = BIT_LIGHT_PAGE
    elif page == "off":
        light_page = 0
    target = (light1 | light_page) if on else (BIT_BACKSTRIP | light1 | light_page)
    wmba.ec_write(EC_ADDR_LIGHT, target)

    tty_dev = tty_override or detect_serialiouart1_tty()
    if not tty_dev:
        raise RuntimeError("could not auto-detect SerialIoUart1 tty; pass --tty /dev/ttyS4")
    ensure_rw(tty_dev, "backstrip serial")

    if raw_level is None:
        if not 0 <= brightness_percent <= 100:
            raise ValueError("strip brightness must be 0..100")
        level = int(brightness_percent * 0.44) & 0xFF
    else:
        level = clamp_u8(raw_level, "raw-level")

    command = BACKLIGHT_COMMAND["off"] if not on else BACKLIGHT_COMMAND[mode]
    packet = build_backstrip_packet(command, r, g, b, clamp_u8(speed, "speed"), level, parse_audio_bytes(audio))
    if print_packet:
        print(f"backstrip packet: {packet.hex(' ')}")
    write_serial_packet(tty_dev, packet)


def full_fan_thresholds(system_mode: int) -> tuple[int, int]:
    if system_mode == 0:
        return 73, 96
    if system_mode == 1:
        return 104, 140
    return 144, 183


def set_system_mode(mode: str) -> None:
    wmba = find_wmba()
    before = wmba.ec_read(EC_ADDR_SYSTEM_MODE) & 0xFF
    target = MODES[mode]
    wmba.ec_write(EC_ADDR_SYSTEM_MODE, target)
    after = wmba.ec_read(EC_ADDR_SYSTEM_MODE) & 0xFF
    send_usb_fan(mode)
    print(f"mode: 0x{before:02X} ({mode_label(before)}) -> 0x{after:02X} ({mode_label(after)})")


def set_full_fan(enabled: bool) -> None:
    wmba = find_wmba()
    before = wmba.ec_read(EC_ADDR_FAN_FULL) & 0xFF
    if enabled:
        system_mode = wmba.ec_read(EC_ADDR_SYSTEM_MODE) & 0xFF
        cpu, gpu = full_fan_thresholds(system_mode)
        wmba.ec_write(EC_ADDR_FAN_FULL, 1)
        wmba.ec_write(0x4C, cpu)
        wmba.ec_write(0x4D, gpu)
        sent = send_usb_fan("full")
    else:
        wmba.ec_write(EC_ADDR_FAN_FULL, 0)
        sent = send_usb_fan("off")
    after = wmba.ec_read(EC_ADDR_FAN_FULL) & 0xFF
    print(f"fan: 0x{before:02X} -> 0x{after:02X}; usb {sent} bytes")


def print_status() -> None:
    wmba = find_wmba()
    system = wmba.ec_read(EC_ADDR_SYSTEM_MODE) & 0xFF
    light = wmba.ec_read(EC_ADDR_LIGHT) & 0xFF
    print(f"system mode          EC[0x40] = 0x{system:02X} ({mode_label(system)})")
    print(f"full fan             EC[0x41] = 0x{wmba.ec_read(EC_ADDR_FAN_FULL) & 0xFF:02X}")
    print(f"cpu fan max          EC[0x06] = {wmba.ec_read(EC_ADDR_FAN_CPU_MAX) & 0xFF}")
    print(f"gpu fan max          EC[0x07] = {wmba.ec_read(EC_ADDR_FAN_GPU_MAX) & 0xFF}")
    print(f"cpu fan              EC[0x08] = {wmba.ec_read(EC_ADDR_FAN_CPU) & 0xFF}")
    print(f"gpu fan              EC[0x09] = {wmba.ec_read(EC_ADDR_FAN_GPU) & 0xFF}")
    print(f"light gates          EC[0x5E] = 0x{light:02X}")
    print(f"gpu/display mode     EC[0xC0] = 0x{wmba.ec_read(EC_ADDR_GPU_MODE) & 0xFF:02X}")
    print(f"usb charge ec        EC[0x4E] = 0x{wmba.ec_read(EC_ADDR_USB_CHARGE) & 0xFF:02X}")


def run_rgb(args: argparse.Namespace) -> None:
    if args.battery_mode:
        state = load_state()
        if not state:
            raise RuntimeError("no saved state found; set RGB first")
        kr, kg, kb = get_saved_rgb_triplet(state, "keyboard_rgb")
        br, bg, bb = get_saved_rgb_triplet(state, "backstrip_rgb")
        send_keyboard(kr, kg, kb, BATTERY_KB_BRIGHTNESS)
        set_backstrip(False, br, bg, bb, state.get("mode", "always"), int(state.get("speed", 1)), 0, None, args.audio, args.tty, args.wmba, args.port, args.page, args.print_packet)
        print("battery-mode: keyboard 15%, backstrip off")
        return

    if args.ac_mode:
        state = load_state()
        if not state:
            raise RuntimeError("no saved state found; set RGB first")
        kr, kg, kb = get_saved_rgb_triplet(state, "keyboard_rgb")
        br, bg, bb = get_saved_rgb_triplet(state, "backstrip_rgb")
        send_keyboard(kr, kg, kb, AC_KB_BRIGHTNESS)
        set_backstrip(True, br, bg, bb, state.get("mode", "always"), int(state.get("speed", 1)), 100, None, args.audio, args.tty, args.wmba, args.port, args.page, args.print_packet)
        print("ac-mode: keyboard 100%, backstrip 100%")
        return

    if args.brightness_only is not None:
        state = load_state()
        if not state:
            raise RuntimeError("no saved state found; set RGB first")
        kb_brightness = clamp_u8(args.brightness_only, "brightness-only")
        kr, kg, kb = get_saved_rgb_triplet(state, "keyboard_rgb")
        br, bg, bb = get_saved_rgb_triplet(state, "backstrip_rgb")
        target = state.get("target", "both")
        strip_brightness = state.get("strip_brightness")
        if target in ("both", "keyboard"):
            send_keyboard(kr, kg, kb, kb_brightness)
        if target in ("both", "backstrip"):
            derived_strip = int(strip_brightness if strip_brightness is not None else round(kb_brightness * 100 / 255))
            set_backstrip(True, br, bg, bb, state.get("mode", "always"), int(state.get("speed", 1)), derived_strip, None, args.audio, args.tty, args.wmba, args.port, args.page, args.print_packet)
            strip_brightness = derived_strip
        save_state(int(state["r"]), int(state["g"]), int(state["b"]), kb_brightness, strip_brightness, state.get("mode", "always"), int(state.get("speed", 1)), target, (kr, kg, kb), (br, bg, bb))
        print(f"brightness: {kb_brightness}/255")
        return

    if args.on:
        state = load_state()
        if not state:
            raise RuntimeError("no saved state found")
        keyboard_rgb = get_saved_rgb_triplet(state, "keyboard_rgb")
        backstrip_rgb = get_saved_rgb_triplet(state, "backstrip_rgb")
        r, g, b = clamp_u8(int(state["r"]), "r"), clamp_u8(int(state["g"]), "g"), clamp_u8(int(state["b"]), "b")
        kb_brightness = clamp_u8(int(state["kb_brightness"]), "kb_brightness")
        strip_brightness = state.get("strip_brightness")
        mode = state.get("mode", "always")
        speed = int(state.get("speed", 1))
        target = state.get("target", "both")
    elif args.off:
        r = g = b = kb_brightness = 0
        keyboard_rgb = (0, 0, 0)
        backstrip_rgb = (0, 0, 0)
        strip_brightness = 0
        mode = args.mode
        speed = args.speed
        target = args.target
    else:
        if args.r is None or args.g is None or args.b is None:
            raise RuntimeError("give R G B, or use rgb --on / rgb --off")
        r, g, b = clamp_u8(args.r, "r"), clamp_u8(args.g, "g"), clamp_u8(args.b, "b")
        kb_brightness = clamp_u8(args.brightness, "brightness")
        keyboard_rgb = (r, g, b)
        backstrip_rgb = (r, g, b)
        strip_brightness = args.strip_brightness
        mode = args.mode
        speed = args.speed
        target = args.target

    if target in ("both", "keyboard"):
        send_keyboard(*keyboard_rgb, kb_brightness)
        print("keyboard: updated")

    saved_strip = strip_brightness
    if target in ("both", "backstrip"):
        strip = int(strip_brightness if strip_brightness is not None else round(kb_brightness * 100 / 255))
        set_backstrip(not args.off, backstrip_rgb[0], backstrip_rgb[1], backstrip_rgb[2], mode, speed, strip, args.raw_level, args.audio, args.tty, args.wmba, args.port, args.page, args.print_packet)
        saved_strip = strip
        print("backstrip: updated")

    if not args.off:
        save_state(r, g, b, kb_brightness, saved_strip, mode, speed, target, keyboard_rgb, backstrip_rgb)


def run_install(args: argparse.Namespace) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("install needs root: sudo ./laptopfunctions install")

    user = args.user or os.environ.get("SUDO_USER") or os.environ.get("USER")
    if not user or user == "root":
        raise RuntimeError("could not detect target user; pass --user gaurish")

    src = Path(__file__).resolve()
    dest = Path("/usr/local/bin/laptopfunctions")
    shutil.copy2(src, dest)
    dest.chmod(0o755)

    subprocess.run(["groupadd", "-f", "laptopfunctions"], check=False)
    subprocess.run(["usermod", "-aG", "laptopfunctions", user], check=False)
    subprocess.run(["usermod", "-aG", "dialout", user], check=False)

    Path("/etc/modules-load.d/acpi_call.conf").write_text("acpi_call\n", encoding="ascii")
    Path("/etc/systemd/system/laptopfunctions-acpi.service").write_text(
        """[Unit]
Description=Prepare acpi_call permissions for laptopfunctions
After=systemd-modules-load.service

[Service]
Type=oneshot
ExecStart=/usr/bin/modprobe acpi_call
ExecStart=/usr/bin/chgrp laptopfunctions /proc/acpi/call
ExecStart=/usr/bin/chmod 0660 /proc/acpi/call

[Install]
WantedBy=multi-user.target
""",
        encoding="ascii",
    )
    Path("/etc/udev/rules.d/90-laptopfunctions.rules").write_text(
        """SUBSYSTEM=="usb", ATTR{idVendor}=="340e", ATTR{idProduct}=="8002", MODE="0666", TAG+="uaccess"
KERNEL=="ttyS[0-9]*", GROUP="dialout", MODE="0660", TAG+="uaccess"
""",
        encoding="ascii",
    )

    subprocess.run(["systemctl", "daemon-reload"], check=False)
    subprocess.run(["systemctl", "enable", "--now", "laptopfunctions-acpi.service"], check=False)
    subprocess.run(["udevadm", "control", "--reload-rules"], check=False)
    subprocess.run(["udevadm", "trigger"], check=False)

    setfacl = shutil.which("setfacl")
    if setfacl and os.path.exists(ACPI_CALL_PATH):
        subprocess.run([setfacl, "-m", f"u:{user}:rw", ACPI_CALL_PATH], check=False)
    tty = detect_serialiouart1_tty()
    if setfacl and tty:
        subprocess.run([setfacl, "-m", f"u:{user}:rw", tty], check=False)

    print("installed: /usr/local/bin/laptopfunctions")
    print("no-sudo setup done. If access still fails, log out/in once for group membership.")


def add_rgb_parser(sub) -> argparse.ArgumentParser:
    p = sub.add_parser("rgb", help="RGB control, alpha.py compatible")
    p.add_argument("r", type=int, nargs="?")
    p.add_argument("g", type=int, nargs="?")
    p.add_argument("b", type=int, nargs="?")
    p.add_argument("brightness", type=int, nargs="?", default=255)
    p.add_argument("--target", choices=("both", "keyboard", "backstrip"), default="both")
    p.add_argument("--off", action="store_true")
    p.add_argument("--on", action="store_true")
    p.add_argument("--brightness-only", type=int, metavar="VALUE")
    p.add_argument("--battery-mode", action="store_true")
    p.add_argument("--ac-mode", action="store_true")
    p.add_argument("--mode", choices=tuple(BACKLIGHT_COMMAND.keys()), default="always")
    p.add_argument("--speed", type=int, default=1)
    p.add_argument("--strip-brightness", type=int)
    p.add_argument("--raw-level", type=int)
    p.add_argument("--audio", default="0,1,2,3")
    p.add_argument("--page", choices=("keep", "on", "off"), default="keep")
    p.add_argument("--wmba")
    p.add_argument("--port", type=lambda v: int(v, 0), default=WMBA_PORT)
    p.add_argument("--tty")
    p.add_argument("--print-packet", action="store_true")
    p.set_defaults(func=run_rgb)
    return p


def parse_args(argv: list[str]) -> argparse.Namespace:
    if not argv:
        argv = ["status"]
    elif argv[0] in MODES:
        argv = ["mode", argv[0]]
    elif argv[0] in ("full", "fullfan", "maxfan"):
        argv = ["fan", "full"]
    elif argv[0] in ("fanoff", "normalfan"):
        argv = ["fan", "off"]
    elif argv[0].isdigit() or (argv[0].startswith("--") and argv[0] not in ("-h", "--help")):
        argv = ["rgb", *argv]

    parser = argparse.ArgumentParser(prog="laptopfunctions")
    sub = parser.add_subparsers(dest="command", required=True)

    add_rgb_parser(sub)

    mode = sub.add_parser("mode", help="read/set quiet balanced gaming")
    mode.add_argument("value", choices=("read", *MODES.keys()))
    mode.set_defaults(func=lambda a: print_status() if a.value == "read" else set_system_mode(a.value))

    fan = sub.add_parser("fan", help="fan read/full/off")
    fan.add_argument("value", choices=("read", "full", "off"))
    fan.set_defaults(func=lambda a: print_status() if a.value == "read" else set_full_fan(a.value == "full"))

    status = sub.add_parser("status", help="read EC status")
    status.set_defaults(func=lambda a: print_status())

    usb_fan = sub.add_parser("usb-fan", help="send fan USB packet")
    usb_fan.add_argument("value", choices=tuple(FAN_USB_PARAMS))
    usb_fan.set_defaults(func=lambda a: print(f"usb fan: {send_usb_fan(a.value)} bytes"))

    install = sub.add_parser("install", help="install command and no-sudo permissions")
    install.add_argument("--user")
    install.set_defaults(func=run_install)

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(list(sys.argv[1:] if argv is None else argv))
    args.func(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit(f"FATAL: {exc}")