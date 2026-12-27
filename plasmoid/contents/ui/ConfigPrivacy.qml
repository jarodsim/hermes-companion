import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kcmutils as KCM
import org.kde.kirigami as Kirigami

KCM.SimpleKCM {
    id: page

    property int cfg_lastTab
    property int cfg_lastTabDefault
    property string error: ""
    property var draft: ({})
    readonly property bool unsavedChanges: Object.keys(draft).some(k => draft[k] !== client.config[k])

    function value(key) { return draft[key] !== undefined ? draft[key] : client.config[key]; }
    function set(key, v) { draft = Object.assign({}, draft, { [key]: v }); }
    function saveConfig() {
        if (unsavedChanges) {
            client.configure(draft, problem => { error = problem; if (!problem) draft = {}; });
        }
    }

    HermesClient { id: client }
    Fmt { id: fmt }

    component Hint: QQC2.Label {
        Layout.fillWidth: true
        Layout.maximumWidth: Kirigami.Units.gridUnit * 26
        wrapMode: Text.Wrap
        font: Kirigami.Theme.smallFont
        opacity: 0.75
    }

    ColumnLayout {
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: !!text
            type: Kirigami.MessageType.Error
            text: fmt.plain(page.error || (client.serviceError ? i18n("Helper service unavailable: %1", client.serviceError) : ""))
        }

        Kirigami.FormLayout {
            Layout.fillWidth: true
            enabled: client.ready

            QQC2.Switch {
                Kirigami.FormData.label: i18n("Privacy mode:")
                text: checked ? i18n("On") : i18n("Off")
                checked: client.privacy.manual
                // Takes effect at once, without waiting for "Apply": whoever turns the mode on is usually in a hurry.
                onToggled: {
                    client.togglePrivacy(problem => page.error = problem);
                    checked = Qt.binding(() => client.privacy.manual);
                }
            }
            RowLayout {
                Kirigami.FormData.label: i18n("Global shortcut:")
                QQC2.Label {
                    text: client.privacy.shortcut || i18n("none")
                    textFormat: Text.PlainText
                }
                QQC2.Button {
                    icon.name: "preferences-desktop-keyboard-shortcut"
                    text: i18n("Change…")
                    onClicked: KCM.KCMLauncher.openSystemSettings("kcm_keys")
                }
            }
            Hint {
                visible: client.ready && !client.privacy.shortcut
                text: i18n("The default combination, Meta+Shift+H, is already taken or was removed. Choose another one under Hermes Companion in the shortcut list.")
            }

            Kirigami.Separator { Kirigami.FormData.isSection: true; Kirigami.FormData.label: i18n("Automatic detection") }

            QQC2.CheckBox {
                text: i18n("Turn on when screen recording or sharing is noticed")
                checked: !!page.value("privacy_auto")
                onToggled: page.set("privacy_auto", checked)
            }
            RowLayout {
                Kirigami.FormData.label: i18n("Situation:")
                Kirigami.Icon {
                    readonly property string level: fmt.detectorLevel(client.privacy)
                    source: fmt.levelIcon(level)
                    color: fmt.levelColor(level)
                    isMask: fmt.levelMask(level)
                    implicitWidth: Kirigami.Units.iconSizes.small
                    implicitHeight: Kirigami.Units.iconSizes.small
                }
                Hint { text: fmt.detectorText(client.privacy); font: Kirigami.Theme.defaultFont; opacity: 1 }
            }
            Hint {
                text: i18n("This is a help, not a guarantee. It does not notice still screenshots (Print key), recorders that read directly from the graphics card, cameras or capture cards, and the first frames may show data. Before recording or sharing, turn the mode on yourself.")
            }

            Kirigami.Separator { Kirigami.FormData.isSection: true; Kirigami.FormData.label: i18n("Keep showing while the mode is on") }

            Repeater {
                model: [
                    { key: "privacy_show_services", text: i18n("Services, channels, memory and default model") },
                    { key: "privacy_show_tasks", text: i18n("Tasks and scheduled jobs") },
                    { key: "privacy_show_sessions", text: i18n("Conversation titles") },
                    { key: "privacy_show_chat", text: i18n("Conversation content and model") },
                    { key: "privacy_show_usage", text: i18n("Usage and costs") },
                    { key: "privacy_show_account", text: i18n("Hermes address and user name") }
                ]
                QQC2.CheckBox {
                    required property var modelData
                    text: modelData.text
                    checked: !!page.value(modelData.key)
                    onToggled: page.set(modelData.key, checked)
                }
            }
            Hint {
                text: i18n("Notifications follow the same choices: whatever is hidden here only produces a generic notice. The connection status always stays visible.")
            }
        }
    }
}
