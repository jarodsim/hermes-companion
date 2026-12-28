#!/usr/bin/env bash
# Removes the widget and the service. With --purge, it also signs out and erases settings and cache.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

purge=
case "${1:-}" in
    "") ;;
    --purge) purge=1 ;;
    *) echo "Usage: $0 [--purge]" >&2; exit 2 ;;
esac

if [ -n "$purge" ] && [ -f "$DBUS_FILE" ]; then
    # Revokes the login on the server and erases the KWallet entry while the service still exists.
    busctl --user --timeout=30 call "$ID.Daemon" "/${ID//.//}/Daemon" "$ID.Daemon1" SignOut >/dev/null \
        || echo "Warning: could not sign out. If there was a login, delete the \"Hermes Companion\" folder in KWallet." >&2
fi
systemctl --user stop "$UNIT" 2>/dev/null || true
busctl --user --quiet call org.kde.kglobalaccel /kglobalaccel org.kde.KGlobalAccel unregister ss "$ID" toggle-privacy >/dev/null 2>&1 || true
if [ -d "$DATA/plasma/plasmoids/$ID" ]; then
    kpackagetool6 --type Plasma/Applet --remove "$ID" >/dev/null
fi
rm -rf "$LIB"
rm -f "$UNIT_FILE" "$DBUS_FILE" "$RUNNER_FILE" "$ICON_FILE"
reload_services
if [ -n "$purge" ]; then
    rm -rf "$CONFIG/hermes-companion" "$CACHE/hermes-companion"
    echo "Hermes Companion removed, with settings, cache and login."
else
    echo "Hermes Companion removed. Settings and login were kept; use --purge to erase everything."
fi
echo "If the widget is still in the panel, remove it there."
