import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import ".."

/** Message field and attachments. Enter sends; Shift+Enter breaks the line. The text only goes away once accepted. */
ColumnLayout {
    id: composer

    required property HermesClient client
    required property Fmt fmt
    property string _interruptError: ""
    readonly property string error: client.draftError || _interruptError
    signal pickFiles()

    readonly property bool canSend: client.online && client.connection.live && client.chat.can_send && !client.chat.running
        && !client.draft.sending && !!(client.draftText.trim() || client.draft.items.length)

    function submit() {
        if (canSend) {
            _interruptError = "";
            client.send();
        }
    }

    spacing: Kirigami.Units.smallSpacing

    DraftItems {
        Layout.fillWidth: true
        client: composer.client
        fmt: composer.fmt
    }

    RowLayout {
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents.ToolButton {
            id: attach
            visible: composer.client.chat.can_send
            enabled: composer.client.canAttach
            icon.name: "mail-attachment"
            display: PlasmaComponents.AbstractButton.IconOnly
            text: i18n("Attach files…")
            onClicked: composer.pickFiles()
            PlasmaComponents.ToolTip { text: parent.text }
        }
        PlasmaComponents.ToolButton {
            visible: composer.client.chat.can_send
            enabled: composer.client.canAttach
            icon.name: "edit-paste"
            display: PlasmaComponents.AbstractButton.IconOnly
            text: i18n("Include what was copied")
            onClicked: composer.client.addCopied(true)
            PlasmaComponents.ToolTip { text: i18n("Include what was copied: text goes along as context, without entering the message") }
        }
        PlasmaComponents.ScrollView {
            Layout.fillWidth: true
            Layout.maximumHeight: Kirigami.Units.gridUnit * 6
            PlasmaComponents.TextArea {
                id: field
                enabled: composer.client.chat.can_send
                readOnly: composer.client.draft.sending
                wrapMode: TextEdit.Wrap
                textFormat: TextEdit.PlainText
                placeholderText: composer.client.chat.gone ? i18n("Start a new chat")
                    : !composer.client.chat.can_send ? i18n("Read-only conversation")
                    : !composer.client.connection.live ? i18n("Waiting for the real-time connection…")
                    : composer.client.chat.title ? i18n("Continue “%1”…", composer.fmt.plain(composer.client.chat.title)) : i18n("Message Hermes…")
                Accessible.name: i18n("Message to Hermes")
                onTextChanged: composer.client.draftText = text
                Component.onCompleted: text = composer.client.draftText
                Keys.onPressed: event => {
                    if ([Qt.Key_Return, Qt.Key_Enter].includes(event.key) && !(event.modifiers & Qt.ShiftModifier)) {
                        composer.submit();
                        event.accepted = true;
                    // leads to the buttons; Shift+Tab already made the way back
                    } else if (event.key === Qt.Key_Tab && !event.modifiers) {
                        field.nextItemInFocusChain().forceActiveFocus(Qt.TabFocusReason);
                        event.accepted = true;
                    } else if (event.matches(StandardKey.Paste) && composer.client.canAttach) {
                        // An image or file becomes an attachment; text follows the normal path and enters the field.
                        event.accepted = composer.client.addCopied(false);
                    }
                }
                Connections {
                    target: composer.client
                    function onDraftTextChanged() {
                        if (field.text !== composer.client.draftText) {
                            field.text = composer.client.draftText;
                        }
                    }
                }
            }
        }
        PlasmaComponents.ToolButton {
            visible: composer.client.chat.running
            icon.name: "media-playback-stop"
            display: PlasmaComponents.AbstractButton.IconOnly
            text: i18n("Stop")
            onClicked: composer.client.interrupt(problem => composer._interruptError = problem)
            PlasmaComponents.ToolTip { text: parent.text }
        }
        PlasmaComponents.ToolButton {
            visible: !composer.client.chat.running
            enabled: composer.canSend
            icon.name: "document-send"
            display: PlasmaComponents.AbstractButton.IconOnly
            text: i18n("Send")
            onClicked: composer.submit()
            PlasmaComponents.ToolTip { text: parent.text }
        }
    }
}
