import QtQuick
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

MouseArea {
    id: compact

    required property HermesClient client
    required property Fmt fmt
    signal activated()
    /** A file was dragged onto the icon: the chat opens to receive it. */
    signal dragged()

    readonly property bool busy: client.chat.running || client.tasks.length > 0
    readonly property string level: fmt.overall(client)

    hoverEnabled: true
    acceptedButtons: Qt.LeftButton | Qt.MiddleButton
    onClicked: mouse => mouse.button === Qt.MiddleButton ? client.openDashboard() : activated()

    Accessible.role: Accessible.Button
    Accessible.name: "Hermes Companion: " + fmt.connectionText(client.connection)
        + (client.privacy.active ? ", " + i18n("Privacy mode is on") : "")
    Accessible.onPressAction: activated()

    DropArea {
        id: drop
        anchors.fill: parent
        enabled: compact.client.canAttach
        onEntered: drag => {
            drag.accepted = drag.hasUrls;
            hold.running = drag.hasUrls;
        }
        onExited: hold.stop()
        onDropped: event => {
            hold.stop();
            if (event.hasUrls) {
                compact.client.addFiles(event.urls);
                event.accept(Qt.CopyAction);  // never move: the file stays where it is
                compact.dragged();
            }
        }
        Timer {
            id: hold
            interval: 500
            onTriggered: compact.dragged()
        }
    }

    Kirigami.Icon {
        id: icon
        anchors.fill: parent
        // From the package, not from the icon theme: the store installs only the widget.
        source: Qt.resolvedUrl("../icons/io.github.jarodsim.hermescompanion.svg")
        active: compact.containsMouse || drop.containsDrag
        opacity: compact.client.online ? 1 : 0.5
    }

    // In the corner opposite to the emblem: both may apply at the same time.
    Kirigami.Icon {
        visible: compact.client.privacy.active
        source: "view-private"
        x: (icon.width - Math.min(icon.width, icon.height)) / 2
        y: (icon.height - Math.min(icon.width, icon.height)) / 2
        width: Math.max(Kirigami.Units.iconSizes.small / 2, Math.round(Math.min(icon.width, icon.height) * 0.5))
        height: width
    }

    // A single emblem: pending question > problem > work in progress. All well = no emblem.
    Rectangle {
        id: badge
        readonly property bool asking: !!compact.client.chat.prompt
        readonly property bool problem: ["bad", "warn"].includes(compact.level)
        readonly property real side: Math.max(Kirigami.Units.iconSizes.small / 2, Math.round(Math.min(icon.width, icon.height) * 0.42))

        visible: asking || problem || compact.busy
        x: (icon.width + Math.min(icon.width, icon.height)) / 2 - width
        y: (icon.height + Math.min(icon.width, icon.height)) / 2 - height
        width: side
        height: side
        radius: side / 2
        color: asking ? Kirigami.Theme.highlightColor
            : problem ? compact.fmt.levelColor(compact.level) : Kirigami.Theme.highlightColor
        border.color: Kirigami.Theme.backgroundColor
        border.width: 1

        PlasmaComponents.Label {
            anchors.centerIn: parent
            text: badge.asking ? "?" : badge.problem ? "!" : ""
            color: badge.asking ? Kirigami.Theme.highlightedTextColor : Kirigami.Theme.backgroundColor
            font.pixelSize: Math.round(badge.side * 0.8)
            font.bold: true
        }
    }
}
