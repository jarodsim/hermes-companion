import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras

ColumnLayout {
    id: page

    required property var view
    readonly property var client: view.client
    readonly property var chat: client.chat
    readonly property var fmt: view.fmt
    property string error: ""
    property string notice: ""
    property bool picking: false

    /** A chat not created yet uses the server default. */
    readonly property bool usesDefault: !chat.session_id
    readonly property var model: usesDefault ? client.model : chat
    readonly property bool differs: !usesDefault && !!chat.model && !!client.model.model
        && (chat.model !== client.model.model || (!!chat.provider && !!client.model.provider && chat.provider !== client.model.provider))

    /** A question from Hermes must not be hidden behind the picker. */
    readonly property bool asked: !!chat.prompt
    onAskedChanged: if (asked) picking = false

    /** The notice is about one chat. It stays when the change has just created it. */
    readonly property string sessionId: chat.session_id
    property string _lastSession
    onSessionIdChanged: {
        if (_lastSession) {
            notice = "";
        }
        _lastSession = sessionId;
    }

    visible: !picking
    spacing: 0

    function pick() {
        notice = "";
        picking = true;
    }

    Connections {
        target: page.client
        function onPrivacyChanged() {
            if (page.client.hides("chat")) {  // the list and the notices also mention what is being used
                page.picking = false;
                page.notice = "";
            }
        }
    }

    // Takes the place of the chat, which still exists with its position and draft.
    Loader {
        parent: page.parent
        anchors.fill: parent
        active: page.picking
        focus: active
        sourceComponent: ModelPicker {
            view: page.view
            onClosed: notice => {
                page.picking = false;
                page.notice = notice;
                modelButton.forceActiveFocus(Qt.OtherFocusReason);
            }
        }
    }

    RowLayout {
        visible: !!page.chat.session_id
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        Layout.leftMargin: Kirigami.Units.largeSpacing
        PlasmaComponents.Label {
            Layout.fillWidth: true
            text: page.chat.title || i18n("Chat")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            font.bold: true
        }
        PlasmaComponents.ToolButton {
            icon.name: "list-add"
            text: i18n("New chat")
            onClicked: page.client.newChat(problem => page.error = problem)
        }
    }

    PlasmaComponents.ScrollView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        PlasmaComponents.ScrollBar.horizontal.policy: PlasmaComponents.ScrollBar.AlwaysOff

        // Not a ListView: it only estimates the height of what is off the screen, and with messages of such different
        // heights the position jumped while scrolling. The service limits the chat to 60 messages.
        contentItem: Flickable {
            id: list

            /** Follows the reply, unless the person scrolled up to read again. */
            property bool follow: true
            property string sessionId

            function endY() { return Math.max(0, contentHeight - height); }
            function scrollTo(y) { contentY = Math.max(0, Math.min(endY(), y)); }
            function toEnd() { if (follow) contentY = endY(); }

            /**
             * Changes only the rows that changed: recreating the messages would lose the position and the selected
             * text.
             */
            function sync() {
                const rows = page.chat.messages.map(m => ({ role: m.role, body: m.text, files: JSON.stringify(m.attachments ?? []) }));
                if (page.chat.partial) {
                    rows.push({ role: "assistant", body: page.chat.partial, files: "[]" });
                }
                if (sessionId !== page.chat.session_id || !rows.length) {
                    sessionId = page.chat.session_id;
                    messages.clear();
                    follow = true;
                }
                // The chat has a maximum size: when a message arrives, the oldest ones may leave. The last row is
                // left out of the comparison, because it may be the reply in progress.
                const last = messages.count - 1;
                const moved = by => {
                    for (let i = by; i < last; i++) {
                        const old = messages.get(i), row = rows[i - by];
                        if (!row || old.role !== row.role || old.body !== row.body || old.files !== row.files) {
                            return false;
                        }
                    }
                    return true;
                };
                let gone = 0;
                while (gone < last && !moved(gone)) {
                    gone++;
                }
                if (gone > 0 && gone < last) {
                    const following = follow, y = contentY - bubbles.itemAt(gone).y + bubbles.itemAt(0).y;
                    messages.remove(0, gone);
                    column.forceLayout();
                    follow = following;
                    if (!follow) {
                        scrollTo(y);
                    }
                }
                rows.forEach((row, i) => i < messages.count ? messages.set(i, row) : messages.append(row));
                if (messages.count > rows.length) {
                    messages.remove(rows.length, messages.count - rows.length);
                }
            }

            clip: true
            contentWidth: width
            contentHeight: column.height
            boundsBehavior: Flickable.StopAtBounds
            activeFocusOnTab: true
            Accessible.role: Accessible.List
            Accessible.name: i18n("Chat messages")

            // Wheel, touchpad, scroll bar and keyboard change contentY without the movement signals of Flickable.
            onContentYChanged: follow = contentY >= endY() - 1
            onContentHeightChanged: toEnd()
            onHeightChanged: toEnd()
            Component.onCompleted: sync()

            Keys.onPressed: event => {
                const line = Kirigami.Units.gridUnit * 3, screen = height - line;
                const target = ({ [Qt.Key_Up]: contentY - line, [Qt.Key_Down]: contentY + line, [Qt.Key_PageUp]: contentY - screen,
                                  [Qt.Key_PageDown]: contentY + screen, [Qt.Key_Home]: 0, [Qt.Key_End]: endY() })[event.key];
                if (target !== undefined) {
                    scrollTo(target);
                    event.accepted = true;
                }
            }

            // Clicking outside the text also takes the keyboard to the list.
            TapHandler { onTapped: list.forceActiveFocus(Qt.MouseFocusReason) }

            Connections {
                target: page
                function onChatChanged() { list.sync(); }
            }
            ListModel { id: messages }

            Column {
                id: column
                width: list.width
                topPadding: Kirigami.Units.smallSpacing
                bottomPadding: Kirigami.Units.smallSpacing
                spacing: Kirigami.Units.smallSpacing

                Repeater {
                    id: bubbles
                    model: messages
                    delegate: Item {
                        id: bubble
                        required property int index
                        required property string role
                        required property string body
                        required property string files
                        readonly property bool mine: role === "user"
                        readonly property var attachments: JSON.parse(files)

                        width: column.width
                        height: box.height

                        Rectangle {
                            id: box
                            x: bubble.mine ? parent.width - width - Kirigami.Units.largeSpacing : Kirigami.Units.largeSpacing
                            width: Math.min(Math.max(body ? label.implicitWidth : 0, attached.implicitWidth) + Kirigami.Units.largeSpacing * 2, parent.width - Kirigami.Units.gridUnit * (bubble.mine ? 4 : 2))
                            height: (label.visible ? label.height : 0) + (attached.visible ? attached.height : 0) + Kirigami.Units.largeSpacing
                            radius: Kirigami.Units.cornerRadius
                            color: bubble.mine ? Qt.alpha(Kirigami.Theme.highlightColor, 0.2) : Qt.alpha(Kirigami.Theme.textColor, 0.06)

                            Kirigami.SelectableLabel {
                                id: label
                                visible: !!bubble.body
                                x: Kirigami.Units.largeSpacing
                                y: Kirigami.Units.largeSpacing / 2
                                width: parent.width - Kirigami.Units.largeSpacing * 2
                                text: bubble.mine ? bubble.body : page.fmt.safeMarkdown(bubble.body)
                                textFormat: bubble.mine ? TextEdit.PlainText : TextEdit.MarkdownText
                                wrapMode: TextEdit.Wrap
                                onLinkActivated: link => page.fmt.openLink(link)
                            }
                            // Only the name: nothing is downloaded from the server to show a conversation.
                            Column {
                                id: attached
                                visible: bubble.attachments.length > 0
                                x: Kirigami.Units.largeSpacing
                                y: Kirigami.Units.largeSpacing / 2 + (label.visible ? label.height : 0)
                                Repeater {
                                    model: bubble.attachments
                                    RowLayout {
                                        required property var modelData
                                        spacing: Kirigami.Units.smallSpacing
                                        Kirigami.Icon {
                                            source: page.fmt.attachmentIcon(parent.modelData.kind)
                                            implicitWidth: Kirigami.Units.iconSizes.small
                                            implicitHeight: Kirigami.Units.iconSizes.small
                                        }
                                        PlasmaComponents.Label {
                                            Layout.maximumWidth: bubble.width - Kirigami.Units.gridUnit * 7
                                            text: page.fmt.attachmentName(parent.modelData)
                                            textFormat: Text.PlainText
                                            elide: Text.ElideMiddle
                                            font: Kirigami.Theme.smallFont
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            PlasmaExtras.PlaceholderMessage {
                parent: list
                anchors.centerIn: parent
                width: parent.width - Kirigami.Units.gridUnit * 4
                visible: messages.count === 0 && !page.chat.running && list.height > implicitHeight
                iconName: "dialog-messages"
                text: page.chat.title ? i18n("No messages to show") : i18n("Talk to Hermes")
                explanation: page.chat.session_id ? "" : i18n("To continue an older conversation, open it in Sessions.")
            }
        }
    }

    RowLayout {
        visible: page.chat.running && !page.chat.prompt
        Layout.fillWidth: true
        Layout.leftMargin: Kirigami.Units.largeSpacing
        Layout.rightMargin: Kirigami.Units.largeSpacing
        PlasmaComponents.BusyIndicator {
            running: parent.visible
            implicitWidth: Kirigami.Units.iconSizes.small
            implicitHeight: Kirigami.Units.iconSizes.small
        }
        PlasmaComponents.Label {
            Layout.fillWidth: true
            text: page.chat.activity || i18n("Working…")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            maximumLineCount: 1
            font: Kirigami.Theme.smallFont
            opacity: 0.75
        }
    }

    // Approval or question from the agent
    Rectangle {
        id: prompt
        readonly property var ask: page.chat.prompt
        visible: !!ask
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        implicitHeight: promptBody.implicitHeight + Kirigami.Units.largeSpacing * 2
        radius: Kirigami.Units.cornerRadius
        color: Qt.alpha(Kirigami.Theme.neutralTextColor, 0.12)
        border.color: Kirigami.Theme.neutralTextColor

        ColumnLayout {
            id: promptBody
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: Kirigami.Units.largeSpacing }

            PlasmaComponents.Label {
                Layout.fillWidth: true
                font.bold: true
                text: prompt.ask?.kind === "approval" ? i18n("Hermes asks for your approval") : i18n("Hermes has a question")
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                visible: !!text
                text: prompt.ask?.text ?? ""
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            PlasmaComponents.ScrollView {
                visible: !!prompt.ask?.command
                Layout.fillWidth: true
                Layout.maximumHeight: Kirigami.Units.gridUnit * 6
                // The whole command, without cuts: it is what is being authorized.
                PlasmaComponents.TextArea {
                    readOnly: true
                    text: prompt.ask?.command ?? ""
                    textFormat: TextEdit.PlainText
                    font: Kirigami.Theme.fixedWidthFont
                    wrapMode: TextEdit.WrapAnywhere
                }
            }
            Flow {
                Layout.fillWidth: true
                spacing: Kirigami.Units.smallSpacing
                Repeater {
                    model: prompt.ask?.choices ?? []
                    PlasmaComponents.Button {
                        required property string modelData
                        text: prompt.ask?.kind !== "approval" ? page.fmt.plain(modelData)
                            : ({ once: i18n("Allow once"), session: i18n("Allow in this chat"), deny: i18n("Deny") })[modelData]
                        onClicked: page.client.answer(prompt.ask.id, modelData, problem => page.error = problem)
                    }
                }
            }
            RowLayout {
                visible: prompt.ask?.kind === "clarify"
                PlasmaComponents.TextField {
                    id: reply
                    Layout.fillWidth: true
                    placeholderText: i18n("Your answer")
                    onAccepted: replyButton.clicked()
                }
                PlasmaComponents.Button {
                    id: replyButton
                    text: i18n("Answer")
                    enabled: !!reply.text.trim()
                    onClicked: if (reply.text.trim()) page.client.answer(prompt.ask.id, reply.text.trim(), problem => { page.error = problem; if (!problem) reply.clear(); })
                }
            }
        }
    }

    Kirigami.InlineMessage {
        Layout.fillWidth: true
        Layout.margins: visible ? Kirigami.Units.smallSpacing : 0
        visible: !!page.notice
        type: Kirigami.MessageType.Warning
        text: page.fmt.plain(page.notice)
        showCloseButton: true
        onVisibleChanged: if (!visible) page.notice = ""
    }

    PlasmaComponents.Label {
        visible: !!text
        Layout.fillWidth: true
        Layout.leftMargin: Kirigami.Units.largeSpacing
        Layout.rightMargin: Kirigami.Units.largeSpacing
        text: composer.error || page.error || page.chat.error
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        maximumLineCount: 4
        elide: Text.ElideRight
        color: Kirigami.Theme.negativeTextColor
    }
    Kirigami.Separator { Layout.fillWidth: true; Layout.topMargin: Kirigami.Units.smallSpacing }
    RowLayout {
        Layout.fillWidth: true
        Layout.leftMargin: Kirigami.Units.smallSpacing
        Layout.rightMargin: Kirigami.Units.largeSpacing
        Layout.topMargin: Kirigami.Units.smallSpacing
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents.ToolButton {
            id: modelButton
            Layout.maximumWidth: page.width * 0.6
            icon.name: page.chat.can_send ? "speedometer" : "view-visible"
            text: page.model.model ? page.fmt.plain(page.model.model) : page.usesDefault ? i18n("Default model")
                : page.chat.can_send && !page.client.connection.live ? i18n("Model to be confirmed") : i18n("Model not reported")
            Accessible.name: i18n("Chat model: %1. %2", text, modelNote.text)
            onClicked: page.pick()
            PlasmaComponents.ToolTip {
                text: page.fmt.plain([page.model.model ? page.fmt.modelName(page.model) : "",
                    page.chat.gone ? i18n("This conversation no longer exists in Hermes") : page.chat.can_send ? i18n("Change the model for this chat only") : i18n("This conversation is read-only here: the model is changed in its original channel")].filter(t => t).join("\n"))
            }
        }
        PlasmaComponents.Label {
            id: modelNote
            Layout.fillWidth: true
            text: page.differs
                ? i18n("server default: %1", page.chat.model === page.client.model.model ? page.fmt.modelName(page.client.model) : page.client.model.model)
                : [page.model.provider, page.model.model && page.client.model.model ? i18n("server default") : ""].filter(t => t).join(" · ")
            textFormat: Text.PlainText
            elide: Text.ElideRight
            maximumLineCount: 1
            font: Kirigami.Theme.smallFont
            opacity: 0.75
        }
    }
    Composer {
        id: composer
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        client: page.client
        fmt: page.fmt
        onPickFiles: page.view.pickFiles()
    }
    Connections {
        target: page.client
        function onSent() { page.error = ""; list.follow = true; list.toEnd(); }
    }
}
