import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras

/**
 * Chooses the model of the open chat. It only exists while on the screen, and only then the list is requested from
 * Hermes.
 */
FocusScope {
    id: picker

    required property var view
    readonly property var client: view.client
    readonly property var fmt: view.fmt

    /** `notice`: what the user needs to know about the change that was made. */
    signal closed(string notice)

    property var providers: []
    property bool loading: true
    property string error
    /** The requested model, while Hermes does not answer. */
    property string pending
    /** The notice from Hermes that waits for the user's decision. */
    property var warning: null

    function load() {
        loading = true;
        error = "";
        client.models((problem, found) => {
            loading = false;
            error = problem;
            providers = found || [];
            fill();
            field.forceActiveFocus();
        });
    }

    /** Each word must be in the name of the model or in the name of the provider. */
    function fill() {
        const words = field.text.toLowerCase().split(/\s+/).filter(w => w);
        const found = [];
        for (const provider of providers) {
            const group = [fmt.plain(provider.name), fmt.plain(provider.note)].filter(t => t).join(" — ");
            for (const m of provider.models) {
                const text = (m.id + " " + provider.name).toLowerCase();
                if (words.every(w => text.includes(w))) {
                    found.push({ group: group, provider: provider.id, name: m.id, current: m.current, detail: fmt.modelDetail(m) });
                }
            }
        }
        rows.clear();
        rows.append(found);
        const at = found.findIndex(r => r.current);
        list.contentItem.currentIndex = found.length ? Math.max(0, at) : -1;
        list.contentItem.positionViewAtIndex(Math.max(0, at), at > 0 ? ListView.Center : ListView.Beginning);
    }

    function choose(row) {
        if (pending) {
            return;
        }
        if (row.current) {
            closed("");
            return;
        }
        pending = row.name;
        error = "";
        client.setModel(row.provider, row.name, answered);
    }

    function confirm() {
        const asked = warning;
        warning = null;
        pending = asked.model;
        client.confirmModel(asked.code, answered);
    }

    function answered(problem, result) {
        pending = "";
        error = problem;
        if (problem) {
            field.forceActiveFocus();
        } else if (result.status === "confirm") {
            warning = result;
            refuse.forceActiveFocus();  // Enter must not accept by mistake
        } else {
            closed(result.notice);
        }
    }

    /** During a request there is no leaving: the answer may be a refusal or a notice, which nobody would see. */
    function back() {
        if (pending) {
            return;
        }
        if (warning) {
            warning = null;
            field.forceActiveFocus();
        } else {
            closed("");
        }
    }

    focus: true
    Keys.onEscapePressed: back()
    Component.onCompleted: load()

    ListModel { id: rows }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        RowLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.smallSpacing
            PlasmaComponents.ToolButton {
                icon.name: "go-previous"
                display: PlasmaComponents.AbstractButton.IconOnly
                text: i18n("Back to the chat")
                enabled: !picker.pending
                onClicked: picker.closed("")
                PlasmaComponents.ToolTip { text: parent.text }
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                text: i18n("Model for this chat")
                elide: Text.ElideRight
                font.bold: true
            }
            PlasmaComponents.BusyIndicator {
                visible: picker.loading || !!picker.pending
                running: visible
                implicitWidth: Kirigami.Units.iconSizes.smallMedium
                implicitHeight: Kirigami.Units.iconSizes.smallMedium
            }
        }
        PlasmaComponents.Label {
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.largeSpacing
            Layout.rightMargin: Kirigami.Units.largeSpacing
            Layout.bottomMargin: Kirigami.Units.smallSpacing
            text: picker.client.model.model
                ? i18n("The change applies to this chat only. New ones, channels and scheduled jobs stay on the server default: %1.", picker.fmt.modelName(picker.client.model))
                : i18n("The change applies to this chat only. New ones, channels and scheduled jobs stay on the server default.")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font: Kirigami.Theme.smallFont
            opacity: 0.75
        }

        RowLayout {
            visible: !!picker.error || !!picker.pending
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.largeSpacing
            Layout.rightMargin: Kirigami.Units.largeSpacing
            Layout.bottomMargin: Kirigami.Units.smallSpacing
            Kirigami.Icon {
                visible: !!picker.error
                source: "dialog-error"
                implicitWidth: Kirigami.Units.iconSizes.small
                implicitHeight: Kirigami.Units.iconSizes.small
                Layout.alignment: Qt.AlignTop
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                text: picker.error || i18n("Asking Hermes to use %1…", picker.pending)
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                Accessible.role: Accessible.AlertMessage
            }
            PlasmaComponents.Button {
                visible: !!picker.error && !picker.providers.length && picker.client.chat.can_send
                icon.name: "view-refresh"
                text: i18n("Try again")
                onClicked: picker.load()
            }
        }

        PlasmaExtras.SearchField {
            id: field
            visible: !picker.warning && picker.providers.length > 0
            focus: true
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.smallSpacing
            Layout.rightMargin: Kirigami.Units.smallSpacing
            maximumLength: 200
            enabled: !picker.pending
            placeholderText: i18n("Search model or provider…")
            Accessible.name: i18n("Search model or provider")
            onTextChanged: picker.fill()
            Keys.onDownPressed: list.contentItem.forceActiveFocus()
            Keys.onReturnPressed: if (rows.count === 1) picker.choose(rows.get(0))
            Keys.onEnterPressed: if (rows.count === 1) picker.choose(rows.get(0))
        }
        ListPage {
            id: list
            visible: !picker.warning
            enabled: !picker.pending
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.topMargin: Kirigami.Units.smallSpacing
            view: picker.view
            emptyIcon: picker.loading ? "" : "search"
            emptyText: picker.loading ? i18n("Reading the available models…") : picker.providers.length ? i18n("No model found")
                : picker.error ? "" : i18n("Hermes has no other models available")
            model: rows
            delegate: EntryRow {
                required property int index
                required property string name
                required property string detail
                required property bool current
                highlighted: ListView.isCurrentItem && ListView.view.activeFocus
                iconName: "checkmark"
                iconShown: current
                mask: true
                text: name
                subtitle: detail
                trailing: current ? i18n("in use") : ""
                onClicked: picker.choose(rows.get(index))
                Keys.onReturnPressed: clicked()
                Keys.onEnterPressed: clicked()
            }
            Component.onCompleted: {
                contentItem.section.property = "group";
                contentItem.section.delegate = heading;
            }
        }
        Component {
            id: heading
            PlasmaExtras.Heading {
                required property string section
                level: 5
                width: ListView.view ? ListView.view.width - Kirigami.Units.largeSpacing * 2 : implicitWidth
                topPadding: Kirigami.Units.smallSpacing
                leftPadding: Kirigami.Units.smallSpacing
                text: section
                textFormat: Text.PlainText
                elide: Text.ElideRight
                opacity: 0.8
            }
        }

        // The notice from Hermes, whole and as it was written.
        ColumnLayout {
            visible: !!picker.warning
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.margins: Kirigami.Units.largeSpacing
            spacing: Kirigami.Units.largeSpacing

            RowLayout {
                spacing: Kirigami.Units.largeSpacing
                Kirigami.Icon {
                    source: "dialog-warning"
                    implicitWidth: Kirigami.Units.iconSizes.medium
                    implicitHeight: Kirigami.Units.iconSizes.medium
                }
                PlasmaComponents.Label {
                    Layout.fillWidth: true
                    text: i18n("Hermes asks for your confirmation to use %1", picker.warning?.model ?? "")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.bold: true
                }
            }
            PlasmaComponents.ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                PlasmaComponents.TextArea {
                    readOnly: true
                    text: picker.warning?.message ?? ""
                    textFormat: TextEdit.PlainText
                    wrapMode: TextEdit.Wrap
                    Accessible.name: i18n("Notice from Hermes")
                    KeyNavigation.priority: KeyNavigation.BeforeItem
                    KeyNavigation.tab: refuse
                }
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                text: i18n("Nothing has changed yet. If you confirm, the model applies to this chat from the next message on.")
                wrapMode: Text.Wrap
                font: Kirigami.Theme.smallFont
                opacity: 0.75
            }
            RowLayout {
                Layout.alignment: Qt.AlignRight
                PlasmaComponents.Button {
                    id: refuse
                    icon.name: "dialog-cancel"
                    text: i18n("Do not change")
                    onClicked: picker.back()
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                    KeyNavigation.tab: accept
                }
                PlasmaComponents.Button {
                    id: accept
                    icon.name: "dialog-warning"
                    text: i18n("Use anyway")
                    onClicked: picker.confirm()
                    Keys.onReturnPressed: clicked()
                    Keys.onEnterPressed: clicked()
                }
            }
        }
    }
}
