import QtQuick
import QtQuick.Dialogs
import org.kde.kirigami as Kirigami
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    readonly property bool inPanel: [PlasmaCore.Types.Horizontal, PlasmaCore.Types.Vertical].includes(Plasmoid.formFactor)
    readonly property bool shown: root.expanded || !inPanel

    switchWidth: Kirigami.Units.gridUnit * 18
    switchHeight: Kirigami.Units.gridUnit * 18

    toolTipMainText: "Hermes Companion"
    toolTipTextFormat: Text.PlainText
    toolTipSubText: {
        if (hermes.serviceError) {
            return i18n("Helper service unavailable");
        }
        const lines = [format.connectionText(hermes.connection)];
        if (hermes.privacy.active) {
            lines.push(i18n("Privacy mode is on"));
        }
        if (hermes.chat.prompt) {
            lines.push(i18n("Hermes is waiting for an answer from you"));
        }
        if (hermes.online && hermes.tasks.length) {
            lines.push(i18np("%1 task running", "%1 tasks running", hermes.tasks.length));
        }
        const next = hermes.cron.find(j => j.enabled && j.next_run);
        if (hermes.online && next) {
            lines.push(i18n("Next: %1, %2", next.name, format.until(next.next_run)));
        }
        return lines.join("\n");
    }

    Plasmoid.icon: "io.github.jarodsim.hermescompanion"
    Plasmoid.status: hermes.chat.prompt ? PlasmaCore.Types.NeedsAttentionStatus
        : hermes.chat.running || hermes.tasks.length ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.PassiveStatus
    Plasmoid.busy: false

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Privacy mode")
            icon.name: "view-private"
            checkable: true
            checked: hermes.privacy.manual
            onTriggered: {
                hermes.togglePrivacy();
                checked = Qt.binding(() => hermes.privacy.manual);
            }
        },
        PlasmaCore.Action {
            text: i18n("Open the Hermes dashboard")
            icon.name: "internet-web-browser"
            enabled: !!hermes.config.url
            onTriggered: hermes.openDashboard()
        },
        PlasmaCore.Action {
            text: i18n("Refresh now")
            icon.name: "view-refresh"
            onTriggered: hermes.refresh()
        }
    ]

    // The panel window goes away when it loses focus. During a drag it must not: the file would fall on whatever was
    // behind it.
    hideOnWindowDeactivate: !receiving.running

    // The focus that the file dialog returns when closing would hide the window again: it comes back right after.
    Timer {
        id: reopen
        interval: 250
        onTriggered: if (!hermes.hides("chat")) root.showChat()
    }
    Timer {
        id: receiving
        interval: 20000
    }

    FileDialog {
        id: picker
        title: i18n("Attach files to the message")
        fileMode: FileDialog.OpenFiles
        onAccepted: hermes.addFiles(selectedFiles)
        // The panel window would stay on top of the file dialog: it leaves while the dialog is open and comes back
        // later.
        onVisibleChanged: {
            if (!visible) {
                reopen.start();
            } else if (root.inPanel) {
                root.expanded = false;
            }
        }
    }
    Connections {
        target: hermes
        function onPrivacyChanged() {
            if (hermes.hides("chat")) {
                picker.close();
            }
        }
    }

    function showChat() {
        Plasmoid.configuration.lastTab = 1;  // applies to the window that was not created yet
        if (root.inPanel) {
            root.expanded = true;
        }
    }

    HermesClient {
        id: hermes
        watching: root.shown
        onShowChat: root.showChat()
    }

    Fmt {
        id: format
        ticking: root.shown
    }

    compactRepresentation: CompactRepresentation {
        client: hermes
        fmt: format
        onActivated: root.expanded = !root.expanded
        onDragged: {
            receiving.restart();
            root.showChat();
        }
    }

    fullRepresentation: FullRepresentation {
        client: hermes
        fmt: format
        expanded: root.expanded
        onPickFiles: picker.open()
        onDropped: receiving.stop()
    }
}
