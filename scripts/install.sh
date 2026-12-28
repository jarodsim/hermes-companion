#!/usr/bin/env bash
# Installs or updates the widget and the helper service for the current user. It can be repeated.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

if [ "$(id -u)" = 0 ]; then
    echo "Run without sudo: the installation is for your user only." >&2
    exit 1
fi
for tool in kpackagetool6 systemctl busctl /usr/bin/python3; do
    command -v "$tool" >/dev/null || { echo "Missing program: $tool" >&2; exit 1; }
done
if ! /usr/bin/python3 -s - <<'PY'
import importlib, sys
if sys.version_info < (3, 11):
    sys.exit("Python 3.11 or newer is required.")
missing = []
for module, package in (("dbus", "python3-dbus"), ("gi.repository.GLib", "python3-gi"), ("websockets.asyncio.client", "python3-websockets")):
    try:
        importlib.import_module(module)
    except ImportError:
        missing.append(package)
if missing:
    sys.exit("Missing packages: " + ", ".join(missing) + "\nOn Debian, Ubuntu and KDE neon, install them with:\n    sudo apt install " + " ".join(missing))
PY
then
    exit 1
fi

# Copies to a folder next to it and swaps at the end: an interrupted copy does not break the current installation.
mkdir -p "$DATA" "$(dirname "$UNIT_FILE")" "$(dirname "$DBUS_FILE")" "$(dirname "$RUNNER_FILE")" "$(dirname "$ICON_FILE")"
rm -rf "$LIB.new"
mkdir "$LIB.new"
cp -r "$ROOT/daemon/hermes_companion" "$LIB.new/"
find "$LIB.new" -name __pycache__ -prune -exec rm -rf {} +
staged="$(mktemp -d)"
trap 'rm -rf "$staged"' EXIT
stage "$staged/plasmoid" "$LIB.new"
rm -rf "$LIB"
mv "$LIB.new" "$LIB"

escaped="$(printf '%s' "$LIB" | sed 's/%/%%/g; s/[&|\\]/\\&/g')"
sed "s|PYTHONPATH=@LIB@|\"PYTHONPATH=$escaped\"|" "$ROOT/packaging/hermes-companion.service.in" > "$UNIT_FILE"
cp "$ROOT/packaging/$ID.Daemon.service" "$DBUS_FILE"
cp "$ROOT/packaging/$ID.krunner.desktop" "$RUNNER_FILE"
# KRunner and Plasma find the icon by name, in the icon theme. The list of widgets uses contents/screenshot.png.
cp "$ROOT/plasmoid/contents/icons/$ID.svg" "$ICON_FILE"

updating=
if [ -d "$DATA/plasma/plasmoids/$ID" ]; then
    updating=1
    kpackagetool6 --type Plasma/Applet --upgrade "$staged/plasmoid" >/dev/null
else
    kpackagetool6 --type Plasma/Applet --install "$staged/plasmoid" >/dev/null
fi

reload_services
systemctl --user try-restart "$UNIT"
# The same signal that System Settings emits when turning a plugin on or off: KRunner and the menu read the list
# again, without restarting and without anything being written to their settings.
busctl --user emit /krunnerrc org.kde.kconfig.notify ConfigChanged 'a{saay}' 1 Plugins 0 || true

echo "Hermes Companion $VERSION installed. In KRunner (Alt+Space), type: hermes your question"
if [ -n "$updating" ]; then
    echo "To load the new interface, restart Plasma (open windows stay open):"
    echo "    systemctl --user restart plasma-plasmashell.service"
else
    echo "Now: right click on the panel, Add or Manage Widgets, look for \"Hermes Companion\"."
fi
