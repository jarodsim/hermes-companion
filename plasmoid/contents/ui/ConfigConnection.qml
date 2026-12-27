import QtQuick
import QtQuick.Controls as QQC2
import QtQuick.Layouts
import org.kde.kcmutils as KCM
import org.kde.kirigami as Kirigami

KCM.SimpleKCM {
    id: page

    readonly property bool addressHidden: client.hides("account")
    readonly property bool unsavedChanges: client.ready && !addressHidden && address.text.trim() !== (client.config.url || "")
    property string error: ""
    // The address comes back before the notice that it is no longer hidden. Without this the field would be empty,
    // and applying the page would erase the setting.
    onAddressHiddenChanged: if (!addressHidden) address.text = client.config.url || ""
    property int cfg_lastTab
    property int cfg_lastTabDefault

    function saveConfig() {
        if (unsavedChanges) {
            client.configure({ url: address.text.trim() }, problem => error = problem);
        }
    }

    HermesClient {
        id: client
        onConfigChanged: if (!address.activeFocus && !page.addressHidden) address.text = config.url || ""
    }
    Fmt { id: fmt }

    ColumnLayout {
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: !!text
            type: Kirigami.MessageType.Error
            text: fmt.plain(page.error || (client.serviceError ? i18n("Helper service unavailable: %1", client.serviceError) : ""))
        }
        Kirigami.InlineMessage {
            Layout.fillWidth: true
            visible: client.online && !client.connection.wallet
            type: Kirigami.MessageType.Warning
            text: i18n("KWallet is not available. The login stays in memory only and will be requested again after a restart.")
        }

        Kirigami.FormLayout {
            Layout.fillWidth: true

            QQC2.TextField {
                id: address
                visible: !page.addressHidden
                Kirigami.FormData.label: i18n("Hermes address:")
                Layout.fillWidth: true
                placeholderText: "http://100.x.y.z:9119"
                inputMethodHints: Qt.ImhUrlCharactersOnly
                enabled: client.ready
                onTextEdited: page.error = ""
            }
            QQC2.Label {
                visible: !page.addressHidden
                Layout.fillWidth: true
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                wrapMode: Text.Wrap
                font: Kirigami.Theme.smallFont
                opacity: 0.75
                text: i18n("The same one you use in the browser to open the dashboard. Without HTTPS, only private network or Tailscale addresses are accepted.")
            }

            QQC2.Label {
                Kirigami.FormData.label: i18n("Hermes address:")
                visible: page.addressHidden
                text: i18n("Hidden by privacy mode")
                font.italic: true
            }

            QQC2.Label {
                Kirigami.FormData.label: i18n("Status:")
                text: {
                    const c = client.connection;
                    return fmt.connectionText(c) + (c.error ? ": " + c.error : "");
                }
                textFormat: Text.PlainText
                Layout.fillWidth: true
                Layout.maximumWidth: Kirigami.Units.gridUnit * 24
                wrapMode: Text.Wrap
            }
            RowLayout {
                Kirigami.FormData.label: i18n("Login:")
                QQC2.Label {
                    visible: !!client.connection.user
                    text: client.connection.user
                    textFormat: Text.PlainText
                }
                QQC2.Button {
                    visible: client.connection.state !== "online"
                    enabled: client.connection.state === "signed_out" && !page.unsavedChanges
                    icon.name: "internet-web-browser"
                    text: i18n("Sign in with the browser")
                    onClicked: client.signIn(problem => page.error = problem)
                }
                QQC2.Button {
                    visible: client.connection.state === "online"
                    icon.name: "system-log-out"
                    text: i18n("Sign out")
                    onClicked: client.signOut(problem => page.error = problem)
                }
            }
            QQC2.Label {
                visible: page.unsavedChanges
                font: Kirigami.Theme.smallFont
                opacity: 0.75
                text: i18n("Apply the address before signing in.")
            }
        }
    }
}
