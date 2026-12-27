import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.plasmoid
import "pages"

PlasmaExtras.Representation {
    id: full

    required property HermesClient client
    required property Fmt fmt
    required property bool expanded

    readonly property bool hasData: client.status.version !== undefined || client.sessions.length > 0
    readonly property bool usable: client.ready && !["unconfigured", "signed_out"].includes(client.connection.state)
        && (client.connection.state === "online" || hasData)

    /** Pages that are entirely hidden. Overview and Activity mix groups and handle each part. */
    readonly property bool pageHidden: [false, client.hides("chat"), client.hides("sessions"), client.hides("tasks"), client.hides("usage"),
        ["services", "sessions", "tasks"].every(g => client.hides(g))][tabs.currentIndex]

    /**
     * What is in the field of the Sessions tab. Kept here so that it is still there when coming back from a
     * conversation.
     */
    property string sessionQuery

    signal pickFiles()
    signal dropped()

    function showChat() { tabs.currentIndex = 1; }
    function openSession(id) {
        client.openSession(id, error => notice.show(error));
        showChat();
    }

    Layout.minimumWidth: Kirigami.Units.gridUnit * 22
    Layout.minimumHeight: Kirigami.Units.gridUnit * 24
    Layout.preferredWidth: Kirigami.Units.gridUnit * 27
    Layout.preferredHeight: Kirigami.Units.gridUnit * 32
    collapseMarginsHint: true

    header: PlasmaExtras.PlasmoidHeading {
        contentItem: ColumnLayout {
            spacing: Kirigami.Units.smallSpacing

            RowLayout {
                spacing: Kirigami.Units.smallSpacing

                Kirigami.Icon {
                    readonly property string level: full.client.serviceError ? "bad" : full.fmt.connectionLevel(full.client.connection)
                    source: full.fmt.levelIcon(level)
                    color: full.fmt.levelColor(level)
                    isMask: full.fmt.levelMask(level)
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: Kirigami.Units.iconSizes.small
                    Layout.leftMargin: Kirigami.Units.smallSpacing
                }
                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                    text: {
                        const c = full.client.connection;
                        if (full.client.serviceError) {
                            return i18n("Helper service unavailable");
                        }
                        const text = full.fmt.connectionText(c);
                        if (["offline", "starting"].includes(c.state) && c.last_ok) {
                            return i18n("%1 · data from %2", text, full.fmt.ago(c.last_ok));
                        }
                        return text;
                    }
                }
                PlasmaComponents.ToolButton {
                    icon.name: full.client.privacy.active ? "view-private" : "view-visible"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: full.client.privacy.shortcut ? i18n("Privacy mode (%1)", full.client.privacy.shortcut) : i18n("Privacy mode")
                    enabled: full.client.ready
                    checkable: true
                    checked: full.client.privacy.manual
                    onClicked: {
                        full.client.togglePrivacy(error => notice.show(error));
                        checked = Qt.binding(() => full.client.privacy.manual);
                    }
                    PlasmaComponents.ToolTip { text: parent.text }
                }
                PlasmaComponents.ToolButton {
                    icon.name: "view-refresh"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: i18n("Refresh now")
                    onClicked: full.client.refresh()
                    PlasmaComponents.ToolTip { text: parent.text }
                }
                PlasmaComponents.ToolButton {
                    icon.name: "internet-web-browser"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: i18n("Open the Hermes dashboard")
                    enabled: !!full.client.config.url
                    onClicked: full.client.openDashboard()
                    PlasmaComponents.ToolTip { text: parent.text }
                }
                PlasmaComponents.ToolButton {
                    icon.name: "configure"
                    display: PlasmaComponents.AbstractButton.IconOnly
                    text: i18n("Configure…")
                    onClicked: Plasmoid.internalAction("configure").trigger()
                    PlasmaComponents.ToolTip { text: parent.text }
                }
            }

            PlasmaComponents.TabBar {
                id: tabs
                Layout.fillWidth: true
                visible: full.usable
                currentIndex: Math.max(0, Math.min(5, Plasmoid.configuration.lastTab))
                onCurrentIndexChanged: Plasmoid.configuration.lastTab = currentIndex

                Repeater {
                    model: [
                        { icon: "view-list-details", text: i18n("Overview") }, { icon: "dialog-messages", text: i18n("Chat") },
                        { icon: "view-list-text", text: i18n("Sessions") }, { icon: "chronometer", text: i18n("Scheduled jobs") },
                        { icon: "office-chart-bar", text: i18n("Usage") }, { icon: "view-history", text: i18n("Activity") }
                    ]
                    PlasmaComponents.TabButton {
                        required property var modelData
                        required property int index
                        icon.name: modelData.icon
                        text: modelData.text
                        // Six labels do not fit in the popup: the name appears in the current tab and in the tooltip
                        // of the others.
                        display: tabs.currentIndex === index ? PlasmaComponents.AbstractButton.TextBesideIcon : PlasmaComponents.AbstractButton.IconOnly
                        width: tabs.currentIndex === index ? implicitWidth : (tabs.width - (tabs.currentItem?.implicitWidth ?? 0)) / 5
                        Accessible.name: modelData.text
                        PlasmaComponents.ToolTip { text: modelData.text; visible: parent.hovered && tabs.currentIndex !== index }
                    }
                }
            }
        }
    }

    contentItem: ColumnLayout {
        spacing: 0

        Kirigami.InlineMessage {
            id: notice
            function show(error) {
                text = full.fmt.plain(error);
                visible = !!error;
            }
            Layout.fillWidth: true
            Layout.margins: visible ? Kirigami.Units.smallSpacing : 0
            type: Kirigami.MessageType.Error
            showCloseButton: true
            visible: false
        }

        // Errors mention names and addresses: one that was already on the screen goes away when the mode turns on.
        Connections {
            target: full.client
            function onShowChat() { full.showChat(); }
            function onPrivacyChanged() {
                if (full.client.privacy.active) {
                    notice.show("");
                }
            }
        }

        Kirigami.InlineMessage {
            Layout.fillWidth: true
            Layout.margins: visible ? Kirigami.Units.smallSpacing : 0
            visible: full.client.ready && full.client.privacy.active
            icon.name: "view-private"
            text: full.fmt.privacyReason(full.client.privacy)
            actions: Kirigami.Action {
                visible: full.client.privacy.manual || full.client.privacy.capturing
                icon.name: "view-visible"
                text: full.client.privacy.manual ? i18n("Turn off") : i18n("Show anyway")
                onTriggered: full.client.privacy.manual ? full.client.togglePrivacy(error => notice.show(error))
                    : full.client.showDuringCapture(error => notice.show(error))
            }
        }
        Kirigami.InlineMessage {
            id: blind
            property bool dismissed: false
            Layout.fillWidth: true
            Layout.margins: visible ? Kirigami.Units.smallSpacing : 0
            visible: full.client.ready && full.client.privacy.auto && !full.client.privacy.active && !dismissed
                && ["unavailable", "unsupported"].includes(full.client.privacy.detector)
            type: Kirigami.MessageType.Warning
            text: i18n("Screen recordings will not be noticed. Turn privacy mode on before recording or sharing.")
            actions: Kirigami.Action {
                icon.name: "dialog-close"
                text: i18n("Got it")
                onTriggered: blind.dismissed = true
            }
        }

        SetupPage {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: !full.usable
            client: full.client
            fmt: full.fmt
        }

        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: full.usable && full.pageHidden
            PlasmaExtras.PlaceholderMessage {
                anchors.centerIn: parent
                width: parent.width - Kirigami.Units.gridUnit * 4
                iconName: "view-private"
                text: i18n("Hidden by privacy mode")
                explanation: full.client.chat.prompt && tabs.currentIndex === 1 ? i18n("Hermes is waiting for an answer from you. Turn the mode off to see it and reply.")
                    : i18n("Hermes keeps working normally.")
            }
        }

        // Each page only exists while it is open. When hidden, it still exists: it keeps the message draft, which
        // also leaves the screen.
        Loader {
            id: page
            Layout.fillWidth: true
            Layout.fillHeight: true
            active: full.usable
            visible: full.usable && !full.pageHidden
            sourceComponent: [overview, chat, sessions, cron, usage, activity][tabs.currentIndex]
        }
    }

    DropArea {
        id: drop
        parent: full
        anchors.fill: parent
        z: 1
        enabled: full.usable && full.client.canAttach
        onEntered: drag => {
            drag.accepted = drag.hasUrls;
            if (drag.hasUrls) {
                full.showChat();
            }
        }
        onDropped: event => {
            full.dropped();
            if (event.hasUrls) {
                full.client.addFiles(event.urls);
                event.accept(Qt.CopyAction);  // never move: the file stays where it is
            }
        }

        Rectangle {
            anchors.fill: parent
            visible: drop.containsDrag
            radius: Kirigami.Units.cornerRadius
            color: Qt.alpha(Kirigami.Theme.backgroundColor, 0.97)
            border.color: Kirigami.Theme.highlightColor
            border.width: 2
            PlasmaExtras.PlaceholderMessage {
                anchors.centerIn: parent
                width: parent.width - Kirigami.Units.gridUnit * 4
                iconName: "mail-attachment"
                text: i18n("Drop to attach")
                explanation: i18n("Nothing is sent to Hermes until you send the message.")
            }
        }
    }

    Component { id: overview; OverviewPage { view: full } }
    Component { id: chat; ChatPage { view: full } }
    Component { id: sessions; SessionsPage { view: full } }
    Component { id: cron; CronPage { view: full } }
    Component { id: usage; UsagePage { view: full } }
    Component { id: activity; ActivityPage { view: full } }

    onExpandedChanged: if (expanded && client.chat.prompt) showChat()
}
