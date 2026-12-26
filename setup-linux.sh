#!/usr/bin/env bash
# Set up Jarvis on Linux (experimental). Run from the project root.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$HERE/.venv"

echo "Jarvis - Linux setup (experimental)"
echo "Folder: $HERE"

cat <<'EOF'
Required system packages (install with your distro's package manager):
  python3 (>=3.12), python3-venv, python3-pip, build-essential
  pywebview backend (pick one):
    GTK: python3-gi gir1.2-webkit2-4.1 gir1.2-gtk-3.0
    Qt:  python3-pyqt5 python3-pyqt5.qtwebengine (or PyQt6)
  Audio/clipboard/screen tools (optional but recommended):
    pulseaudio-utils (pactl), alsa-utils (amixer), xclip or xsel, wl-clipboard,
    wmctrl, xdotool, libnotify-bin (notify-send), scrot or grim, mss (pip)
  Optional: playerctl for media keys.
EOF

if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 not found." >&2
    exit 1
fi

if [ ! -d "$VENV" ]; then
    python3 -m venv "$VENV"
fi

# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --upgrade pip
pip install -e "$HERE"

echo
echo "Done. Run:"
echo "  source $VENV/bin/activate && jarvis --doctor"
echo "  source $VENV/bin/activate && jarvis"
echo "Note: pure Wayland has limited support; X11 is recommended. NVIDIA_NIM_API_KEY env var is supported."
