import QtQuick

ListPage {
    id: page
    emptyIcon: "view-history"
    emptyText: view.client.privacy.active ? i18n("Nothing to show in privacy mode") : i18n("Nothing recorded yet")
    model: view.client.activity
    delegate: EntryRow {
        required property var modelData
        readonly property bool isSession: ["session", "reply"].includes(modelData.kind) && !!modelData.ref
        iconName: !modelData.ok ? page.view.fmt.levelIcon("bad")
            : ({ session: "dialog-messages", reply: "mail-replied-symbolic", cron: "chronometer", connection: "network-connect" })[modelData.kind] || "dialog-information"
        text: modelData.text
        subtitle: ({ session: i18n("Session"), reply: i18n("Reply in the widget"), cron: modelData.ok ? i18n("A scheduled job finished") : i18n("Scheduled job failed"),
                     connection: i18n("Connection"), gateway: "Gateway", platform: i18n("Channel") })[modelData.kind] || ""
        trailing: page.view.fmt.ago(modelData.ts)
        interactive: isSession
        onClicked: if (isSession) page.view.openSession(modelData.ref)
    }
}
