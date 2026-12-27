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

            QQC2.SpinBox {
                Kirigami.FormData.label: i18n("Check the status, widget open:")
                from: 5; to: 300
                value: page.value("poll_visible") ?? 15
                textFromValue: v => i18np("%1 second", "%1 seconds", v)
                valueFromText: t => parseInt(t) || from
                onValueModified: page.set("poll_visible", value)
            }
            QQC2.SpinBox {
                Kirigami.FormData.label: i18n("Widget closed:")
                from: 30; to: 1800; stepSize: 30
                value: page.value("poll_hidden") ?? 60
                textFromValue: v => i18np("%1 second", "%1 seconds", v)
                valueFromText: t => parseInt(t) || from
                onValueModified: page.set("poll_hidden", value)
            }
            QQC2.Label {
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                wrapMode: Text.Wrap
                font: Kirigami.Theme.smallFont
                opacity: 0.75
                text: i18n("Sessions, tasks and scheduled jobs arrive as events. No check ever uses the language model.")
            }
            QQC2.SpinBox {
                Kirigami.FormData.label: i18n("Statistics period:")
                from: 1; to: 365
                value: page.value("usage_days") ?? 30
                textFromValue: v => i18np("%1 day", "%1 days", v)
                valueFromText: t => parseInt(t) || from
                onValueModified: page.set("usage_days", value)
            }

            Kirigami.Separator { Kirigami.FormData.isSection: true; Kirigami.FormData.label: i18n("Notifications") }

            Repeater {
                model: [
                    { key: "notify_connection", text: i18n("Hermes, the Gateway or a channel going down and coming back") },
                    { key: "notify_cron_error", text: i18n("A scheduled job failed") },
                    { key: "notify_cron_ok", text: i18n("A scheduled job finished") },
                    { key: "notify_reply", text: i18n("A reply is ready while the widget is closed") }
                ]
                QQC2.CheckBox {
                    required property var modelData
                    text: modelData.text
                    checked: !!page.value(modelData.key)
                    onToggled: page.set(modelData.key, checked)
                }
            }
            QQC2.Label {
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                wrapMode: Text.Wrap
                font: Kirigami.Theme.smallFont
                opacity: 0.75
                text: i18n("The answer to a question asked from KRunner is always announced.")
            }
        }
    }
}
