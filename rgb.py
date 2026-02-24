from __future__ import annotations

import argparse
import glob
import json
import os
import re
import struct
import sys
import termios
import time
from dataclasses import dataclass
from pathlib import Path

STATE_FILE = Path.home() / ".config" / "alpha_state.json"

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
EC_ADDR_LIGHT = 0x5E
BIT_KEYBOARD = 0x01
BIT_BACKSTRIP = 0x02
BIT_LIGHT_PAGE = 0x80

BACKLIGHT_COMMAND = {
    "off": 0,
    "always": 1,
    "breath": 2,
    "rythm": 3,
    "jump": 4,
    "round": 5,
    "cover": 6,
    "slice": 7,
    "balance": 8,
    "game": 9,
    "raw_backlight": 15,
}


def clamp_u8(value: int, name: str) -> int:
    if not 0 <= value <= 255:
        raise ValueError(f"{name} must be 0..255")
    return value


def save_state(
    r: int,
    g: int,
    b: int,
    kb_brightness: int,
    strip_brightness: int | None,
    mode: str,
    speed: int,
    target: str,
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
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state))


def load_state() -> dict | None:
    if not STATE_FILE.exists():
        return None
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return None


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


def build_keyboard_packet(r: int, g: int, b: int, brightness: int) -> bytes:
    payload = bytes(
        [
            0x00,
            0x11,
            0x00,
            0x00,
            0x00,
            0x00,
            0x00,
            r & 0xFF,
            g & 0xFF,
            b & 0xFF,
            brightness & 0xFF,
        ]
    )
    checksum = sum(payload) & 0xFF
    return payload + bytes([checksum])


def send_keyboard(r: int, g: int, b: int, brightness: int) -> None:
    try:
        import usb.core
        import usb.util
    except Exception as exc:
        raise RuntimeError(f"pyusb is required for keyboard control: {exc}")

    dev = usb.core.find(idVendor=USB_VID, idProduct=USB_PID)
    if dev is None:
        raise RuntimeError(
            f"keyboard USB device not found (VID={USB_VID:04x} PID={USB_PID:04x})"
        )

    packet = build_keyboard_packet(r, g, b, brightness)
    detached = False

    try:
        if dev.is_kernel_driver_active(USB_IFACE):
            dev.detach_kernel_driver(USB_IFACE)
            detached = True
    except Exception:
        pass

    try:
        usb.util.claim_interface(dev, USB_IFACE)
        dev.write(USB_EP_OUT, packet)
        time.sleep(0.05)
    finally:
        try:
            usb.util.release_interface(dev, USB_IFACE)
        except Exception:
            pass
        if detached:
            try:
                dev.attach_kernel_driver(USB_IFACE)
            except Exception:
                pass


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
        p = struct.pack("<II", WMBA_MAGIC, 0x01) + (b"\x00" * 16)
        ret = self.call(1, p)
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

    def ec_read_ram_cmd(self, addr: int) -> int:
        self.io_write(0x94, 0x00)
        self.io_write(0x92, 0x01)
        self.io_write(0x90, 0x00)
        self.io_write(0x91, addr & 0xFF)
        self.io_write(0x93, 0xA0)
        return self.io_read(0xA0)

    def ec_write_ram_cmd(self, addr: int, value: int) -> None:
        self.io_write(0x94, 0x00)
        self.io_write(0x91, 0x00)
        self.io_write(0x92, 0x00)
        self.io_write(0x92, 0x01)
        self.io_write(0x90, 0x00)
        self.io_write(0x91, addr & 0xFF)
        self.io_write(0xA0, value & 0xFF)
        self.io_write(0x93, 0xA1)


def find_wmba(path_arg: str | None, port: int) -> Wmba:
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


def detect_serialiouart1_tty() -> str | None:
    for tty_path in sorted(glob.glob("/sys/class/tty/ttyS*")):
        uid_path = os.path.join(tty_path, "device", "firmware_node", "uid")
        try:
            with open(uid_path, "r", encoding="ascii", errors="ignore") as f:
                uid = f.read().strip()
        except OSError:
            continue
        if uid.lower() == "serialiouart1":
            return "/dev/" + os.path.basename(tty_path)
    return None


def parse_audio_bytes(spec: str) -> tuple[int, int, int, int]:
    parts = [p.strip() for p in spec.split(",") if p.strip()]
    if len(parts) != 4:
        raise ValueError("audio must be 4 comma-separated bytes, e.g. 0,1,2,3")
    vals = tuple(clamp_u8(int(p, 0), f"audio[{i}]") for i, p in enumerate(parts))
    return vals


def build_backstrip_packet(
    command: int,
    r: int,
    g: int,
    b: int,
    speed: int,
    level_raw: int,
    audio4: tuple[int, int, int, int],
) -> bytes:
    p = bytearray(17)
    p[0] = 0x34
    p[1] = 0x0E
    p[2] = command & 0xFF
    p[3] = r & 0xFF
    p[5] = g & 0xFF
    p[7] = b & 0xFF
    p[9] = speed & 0xFF
    p[10] = level_raw & 0xFF
    if command in (3, 4, 5, 6):
        p[12], p[13], p[14], p[15] = audio4
    return bytes(p)


def write_serial_packet(tty_dev: str, packet: bytes) -> None:
    fd = os.open(tty_dev, os.O_RDWR | os.O_NOCTTY | os.O_SYNC)
    try:
        attrs = termios.tcgetattr(fd)
        attrs[0] = 0
        attrs[1] = 0
        attrs[3] = 0
        attrs[2] &= ~(
            termios.PARENB
            | termios.CSTOPB
            | termios.CSIZE
            | getattr(termios, "CRTSCTS", 0)
        )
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


def ensure_rw_access(path: str, label: str) -> None:
    if not os.path.exists(path):
        raise RuntimeError(f"missing {path}")
    if not os.access(path, os.R_OK | os.W_OK):
        raise RuntimeError(
            f"{label} is not readable/writable for this user: {path}. "
            "Grant access via group/udev/ACL, or run with sudo."
        )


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
    wmba_path: str | None,
    wmba_port: int,
    page: str,
    tty_override: str | None,
    print_packet: bool,
) -> None:
    if not os.path.exists(ACPI_CALL_PATH):
        raise RuntimeError(
            "missing /proc/acpi/call (run once: sudo modprobe acpi_call)"
        )
    ensure_rw_access(ACPI_CALL_PATH, "ACPI call interface")

    wmba = find_wmba(wmba_path, wmba_port)

    before = wmba.ec_read_ram_cmd(EC_ADDR_LIGHT) & 0xFF
    light1 = before & BIT_KEYBOARD
    light_page = before & BIT_LIGHT_PAGE
    if page == "on":
        light_page = BIT_LIGHT_PAGE
    elif page == "off":
        light_page = 0

    target = (light1 | light_page) if on else (BIT_BACKSTRIP | light1 | light_page)
    wmba.ec_write_ram_cmd(EC_ADDR_LIGHT, target)
    after = wmba.ec_read_ram_cmd(EC_ADDR_LIGHT) & 0xFF

    tty_dev = tty_override or detect_serialiouart1_tty()
    if not tty_dev:
        raise RuntimeError(
            "could not auto-detect SerialIoUart1 tty; pass --tty /dev/ttyS4"
        )
    if not os.path.exists(tty_dev):
        raise RuntimeError(f"serial device not found: {tty_dev}")
    ensure_rw_access(tty_dev, "Backstrip serial device")

    audio4 = parse_audio_bytes(audio)
    if raw_level is not None:
        level = clamp_u8(raw_level, "raw-level")
    else:
        if not 0 <= brightness_percent <= 100:
            raise ValueError("backstrip brightness must be 0..100")
        level = int(brightness_percent * 0.44) & 0xFF

    command = BACKLIGHT_COMMAND["off"] if not on else BACKLIGHT_COMMAND[mode]
    packet = build_backstrip_packet(command, r, g, b, speed, level, audio4)

    if print_packet:
        print(f"backstrip packet ({len(packet)}): {packet.hex(' ')}")

    write_serial_packet(tty_dev, packet)

    print(f"backstrip wmba: {wmba.method_path}")
    print(f"backstrip tty : {tty_dev}")
    print(f"backstrip ec  : 0x{before:02X} -> 0x{after:02X}")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Unified keyboard + backstrip RGB control")
    p.add_argument("r", type=int, nargs="?", help="Red 0..255")
    p.add_argument("g", type=int, nargs="?", help="Green 0..255")
    p.add_argument("b", type=int, nargs="?", help="Blue 0..255")
    p.add_argument(
        "brightness",
        type=int,
        nargs="?",
        default=255,
        help="Keyboard brightness 0..255",
    )

    p.add_argument(
        "--target",
        choices=("both", "keyboard", "backstrip"),
        default="both",
        help="Which lighting target to control",
    )
    p.add_argument("--off", action="store_true", help="Turn selected target(s) off")
    p.add_argument("--on", action="store_true", help="Restore saved colors")

    p.add_argument(
        "--mode",
        choices=tuple(BACKLIGHT_COMMAND.keys()),
        default="always",
        help="Backstrip effect mode",
    )
    p.add_argument("--speed", type=int, default=1, help="Backstrip speed byte 0..255")
    p.add_argument(
        "--strip-brightness",
        type=int,
        help="Backstrip brightness percent 0..100 (default derives from keyboard brightness)",
    )
    p.add_argument("--raw-level", type=int, help="Backstrip raw l1 byte 0..255")
    p.add_argument(
        "--audio", default="0,1,2,3", help="Audio bytes fd1..fd4 for audio modes"
    )
    p.add_argument(
        "--page",
        choices=("keep", "on", "off"),
        default="keep",
        help="Backstrip page bit policy",
    )
    p.add_argument("--wmba", help="Override WMBA ACPI path")
    p.add_argument(
        "--port",
        type=lambda v: int(v, 0),
        default=WMBA_PORT,
        help="WMBA MemIO port (default: 0x300)",
    )
    p.add_argument(
        "--tty", help="Override serial tty (default auto-detect SerialIoUart1)"
    )
    p.add_argument(
        "--print-packet", action="store_true", help="Print backstrip serial packet hex"
    )

    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.on:
        state = load_state()
        if not state:
            raise RuntimeError("no saved state found")
        r = state["r"]
        g = state["g"]
        b = state["b"]
        kb_brightness = state["kb_brightness"]
        strip_brightness = state.get("strip_brightness")
        mode = state.get("mode", "always")
        speed = state.get("speed", 1)
        target = state.get("target", "both")
        args.mode = mode
        args.speed = speed
        args.target = target
        if strip_brightness is not None:
            args.strip_brightness = strip_brightness
    elif args.off:
        r = g = b = 0
        kb_brightness = 0
    else:
        if args.r is None or args.g is None or args.b is None:
            raise RuntimeError("provide R G B (or use --off / --on)")
        r = clamp_u8(args.r, "r")
        g = clamp_u8(args.g, "g")
        b = clamp_u8(args.b, "b")
        kb_brightness = clamp_u8(args.brightness, "brightness")

    do_keyboard = args.target in ("both", "keyboard")
    do_backstrip = args.target in ("both", "backstrip")

    if do_keyboard:
        send_keyboard(r, g, b, kb_brightness)
        print("keyboard: updated")

    if do_backstrip:
        strip_brightness = (
            args.strip_brightness
            if args.strip_brightness is not None
            else int(round(kb_brightness * 100 / 255))
        )
        set_backstrip(
            on=not args.off,
            r=r,
            g=g,
            b=b,
            mode=args.mode,
            speed=clamp_u8(args.speed, "speed"),
            brightness_percent=strip_brightness,
            raw_level=args.raw_level,
            audio=args.audio,
            wmba_path=args.wmba,
            wmba_port=args.port,
            page=args.page,
            tty_override=args.tty,
            print_packet=args.print_packet,
        )

    if not args.off:
        save_state(
            r=r,
            g=g,
            b=b,
            kb_brightness=kb_brightness,
            strip_brightness=args.strip_brightness,
            mode=args.mode,
            speed=args.speed,
            target=args.target,
        )


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        sys.exit(f"FATAL: {exc}")
