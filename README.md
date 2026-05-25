# laptopfunctions

Linux tool for controlling system features on Infinix GT Book laptops without needing Windows.

## Disclaimer

This tool exists because Infinix provides no official Linux support for the GT Book. Users shouldn't have to boot into Windows just to change keyboard colors, switch performance modes, or control their fans. If you don't have Windows installed at all (like me), you literally cannot control basic hardware features of a laptop you own -- there is no alternative. This is a community reverse-engineering effort made in good faith -- no proprietary code, no circumvention of DRM, no ill intent. Just making hardware we own actually usable on the OS of our choice. It may not be perfect, but it's something over nothing.

## Requirements

- Python 3.8+
- `pyusb`
- `acpi_call` kernel module

## Install

```bash
sudo ./main.py install
```

This copies the script to `/usr/local/bin/laptopfunctions`, sets up udev rules, a systemd service for `acpi_call` permission management, and adds your user to the required groups (`laptopfunctions`, `dialout`). Log out and back in for group membership to take effect.

## Usage

```
laptopfunctions <subcommand> [args]
```

No subcommand defaults to `status`. RGB values as bare args or `--on/--off` auto-route to `laptopfunctions rgb ...`.

### RGB Lighting

```bash
laptopfunctions rgb 255 0 0           # Red at full brightness
laptopfunctions rgb 0 255 0 128       # Green at 50% keyboard brightness
laptopfunctions rgb --off             # Turn off all lights
laptopfunctions rgb --on              # Restore saved colors
laptopfunctions rgb --battery-mode    # Keyboard 15%, backstrip off
laptopfunctions rgb --ac-mode         # Keyboard 100%, backstrip 100%
laptopfunctions rgb --brightness-only 128   # Change brightness only
```

#### RGB Options

| Option | Description |
|--------|-------------|
| `--target` | `both`, `keyboard`, or `backstrip` |
| `--off` | Turn selected lights off |
| `--on` | Restore saved state |
| `--battery-mode` | Dim keyboard, kill backstrip |
| `--ac-mode` | Full brightness keyboard + backstrip |
| `--brightness-only VALUE` | Change brightness without changing color |
| `--mode` | Backstrip effect: `off`, `always`, `breath`, `rythm`, `jump`, `round`, `cover`, `slice`, `balance`, `game` |
| `--speed` | Backstrip effect speed (0-255) |
| `--strip-brightness` | Backstrip brightness percent (0-100) |
| `--raw-level` | Backstrip raw level byte (0-255) |
| `--audio` | Audio bytes for effects (default: `0,1,2,3`) |
| `--page` | Backstrip page bit policy: `keep`, `on`, `off` |
| `--wmba` | Override WMBA ACPI path |
| `--port` | WMBA MemIO port (default: `0x300`) |
| `--tty` | Override serial tty |
| `--print-packet` | Print backstrip serial packet hex |

### System Mode

```bash
laptopfunctions mode gaming          # Switch to gaming mode
laptopfunctions mode balanced        # Balanced/performance mode
laptopfunctions mode quiet           # Quiet/office mode
laptopfunctions mode read            # Read current mode
```

Shortcuts also work: `laptopfunctions gaming`, `laptopfunctions quiet`, `laptopfunctions balanced`.

### Fan Control

```bash
laptopfunctions fan full             # Max fans
laptopfunctions fan off              # Normal fans
laptopfunctions fan read             # Read fan status
```

Shortcuts: `laptopfunctions full`, `laptopfunctions fanoff`.

### USB Fan

```bash
laptopfunctions usb-fan gaming       # Send fan USB packet directly
```

### Status

```bash
laptopfunctions status               # Read all EC registers (mode, fans, lights, GPU, USB charge)
```

## State

RGB state is saved to `~/.local/state/laptopfunctions/state.json`. Override with `$LAPTOPFUNCTIONS_STATE`. Legacy state files from `alpha.py` are also checked automatically.