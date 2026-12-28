# Paths used by the scripts. Everything stays in the user's folder: no script asks for sudo.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ID="io.github.jarodsim.hermescompanion"
UNIT="hermes-companion.service"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}"
LIB="$DATA/hermes-companion"
UNIT_FILE="$CONFIG/systemd/user/$UNIT"
DBUS_FILE="$DATA/dbus-1/services/$ID.Daemon.service"
RUNNER_FILE="$DATA/krunner/dbusplugins/$ID.desktop"
ICON_FILE="$DATA/icons/hicolor/scalable/apps/$ID.svg"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/daemon/hermes_companion/__init__.py")"

# The interface as it is installed: a copy with the compiled translations. The ones of the service go to the second folder.
stage() {
    cp -r "$ROOT/plasmoid" "$1"
    /usr/bin/python3 "$ROOT/scripts/translations.py" build "$1" "$2"
}

reload_services() {
    systemctl --user daemon-reload
    busctl --user --quiet call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig || true
}
