import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras
import org.kde.plasma.plasmoid
import ".."

/** What is missing to use the widget, with a button that solves it. */
Item {
    id: setup

    required property HermesClient client
    required property Fmt fmt
    property string error: ""
    readonly property string kind: client.serviceError ? "service" : !client.ready ? "loading" : client.connection.state

    PlasmaExtras.PlaceholderMessage {
        anchors.centerIn: parent
        width: parent.width - Kirigami.Units.gridUnit * 4
        iconName: ({ service: "dialog-error", unconfigured: "network-connect", signed_out: "dialog-password", offline: "network-disconnect", error: "dialog-warning" })[setup.kind] || "dialog-messages"
        text: ({
            service: i18n("The helper service did not respond"), unconfigured: i18n("Connect to your Hermes"), signed_out: i18n("Sign in to Hermes"),
            offline: i18n("Hermes unreachable"), error: i18n("Check the address"), starting: i18n("The Gateway is starting")
        })[setup.kind] || i18n("Connecting…")
        explanation: {
            const c = setup.client.connection;
            if (setup.error) {
                return setup.fmt.plain(setup.error);
            }
            switch (setup.kind) {
            case "service":
                return i18n("The widget needs its helper service, which is installed separately. Details: %1", setup.fmt.plain(setup.client.serviceError));
            case "unconfigured":
                return i18n("Enter the Hermes address, for example the one in your Tailscale network.");
            case "signed_out":
                return c.login === "waiting" ? i18n("Finish signing in on the page that opened in your browser.")
                    : setup.fmt.plain(c.error) || i18n("Signing in happens in the browser, on the page of Hermes itself.");
            }
            return setup.fmt.plain(c.error);
        }

        helpfulAction: Kirigami.Action {
            enabled: !["loading", "connecting"].includes(setup.kind)
            icon.name: ({ unconfigured: "configure", error: "configure", signed_out: "internet-web-browser" })[setup.kind] || "view-refresh"
            text: ({ unconfigured: i18n("Configure…"), error: i18n("Configure…"),
                     signed_out: setup.client.connection.login === "waiting" ? i18n("Open again") : i18n("Sign in with the browser") })[setup.kind] || i18n("Try now")
            onTriggered: {
                setup.error = "";
                if (["unconfigured", "error"].includes(setup.kind)) {
                    Plasmoid.internalAction("configure").trigger();
                } else if (setup.kind === "signed_out") {
                    setup.client.signIn(error => setup.error = error);
                } else if (setup.kind === "service") {
                    setup.client._attach();
                } else {
                    setup.client.refresh();
                }
            }
        }

        PlasmaComponents.Button {
            readonly property string website: Plasmoid.metaData.website
            Layout.alignment: Qt.AlignHCenter
            visible: setup.kind === "service" && website !== ""
            icon.name: "internet-web-browser"
            text: i18n("How to install it")
            onClicked: Qt.openUrlExternally(website)
        }
    }
}
