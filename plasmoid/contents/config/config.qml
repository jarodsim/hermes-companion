import QtQuick
import org.kde.plasma.configuration

ConfigModel {
    ConfigCategory {
        name: i18n("Connection")
        icon: "network-connect"
        source: "ConfigConnection.qml"
    }
    ConfigCategory {
        name: i18n("Updates and notifications")
        icon: "preferences-desktop-notification"
        source: "ConfigBehavior.qml"
    }
    ConfigCategory {
        name: i18n("Privacy")
        icon: "view-private"
        source: "ConfigPrivacy.qml"
    }
}
