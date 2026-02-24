# Infinix GT Book RGB Control

Linux tool for controlling RGB lighting on Infinix GT Book laptops without needing Windows.

## Requirements

- Python 3.8+
- `pyusb` (for keyboard control)
- `acpi_call` kernel module (for backstrip control)

## Setup

```bash
sudo modprobe acpi_call
pip install pyusb
```

## Usage

```bash
python rgb.py R G B [brightness]
```

### Examples

```bash
python rgb.py 255 0 0        # Red at full brightness
python rgb.py 0 255 0 128    # Green at 50% brightness
python rgb.py --off          # Turn off all lights
python rgb.py --on           # Restore saved colors
```

### Options

| Option | Description |
|--------|-------------|
| `--target` | `both`, `keyboard`, or `backstrip` |
| `--off` | Turn selected lights off |
| `--on` | Restore saved state |
| `--mode` | Backstrip effect: `off`, `always`, `breath`, `rythm`, `jump`, `round`, `cover`, `slice`, `balance`, `game` |
| `--speed` | Backstrip effect speed (0-255) |
| `--strip-brightness` | Backstrip brightness percent (0-100) |
