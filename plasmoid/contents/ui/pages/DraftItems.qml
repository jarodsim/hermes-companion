import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import ".."

/** What goes along with the next message, before leaving the computer. */
ColumnLayout {
    id: draft

    required property HermesClient client
    required property Fmt fmt
    readonly property var items: client.draft.items
    readonly property var suspects: items.filter(i => i.warning)

    visible: items.length > 0
    spacing: Kirigami.Units.smallSpacing

    PlasmaComponents.ScrollView {
        id: scroll
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(flow.implicitHeight, Kirigami.Units.gridUnit * 7.5)
        PlasmaComponents.ScrollBar.horizontal.policy: PlasmaComponents.ScrollBar.AlwaysOff
        contentWidth: availableWidth

        Flow {
            id: flow
            width: scroll.availableWidth
            spacing: Kirigami.Units.smallSpacing

            Repeater {
                model: draft.items
                delegate: Rectangle {
                    id: chip
                    required property var modelData
                    readonly property string detail: modelData.kind === "text" ? i18np("%1 character", "%1 characters", modelData.size) : draft.fmt.bytes(modelData.size)

                    readonly property real half: Math.floor((flow.width - flow.spacing) / 2)
                    width: half < Kirigami.Units.gridUnit * 10 ? flow.width : half
                    height: row.implicitHeight + Kirigami.Units.smallSpacing * 2
                    radius: Kirigami.Units.cornerRadius
                    color: Qt.alpha(Kirigami.Theme.textColor, 0.06)
                    border.width: modelData.warning ? 1 : 0
                    border.color: Kirigami.Theme.neutralTextColor
                    Accessible.role: Accessible.ListItem
                    Accessible.name: draft.fmt.attachmentName(modelData) + ", " + detail

                    HoverHandler { id: hover }
                    PlasmaComponents.ToolTip {
                        visible: hover.hovered && !remove.hovered
                        // The whole name or the beginning of the copied text, to check before sending.
                        text: draft.fmt.plain(chip.modelData.kind === "text" ? chip.modelData.preview : chip.modelData.name)
                    }

                    RowLayout {
                        id: row
                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: Kirigami.Units.smallSpacing }
                        spacing: Kirigami.Units.smallSpacing

                        Item {
                            implicitWidth: Kirigami.Units.iconSizes.medium
                            implicitHeight: Kirigami.Units.iconSizes.medium
                            Image {
                                id: thumb
                                anchors.fill: parent
                                // Only a file from here, chosen by the user, decoded already reduced.
                                source: chip.modelData.thumb.startsWith("file:///") ? chip.modelData.thumb : ""
                                sourceSize: Qt.size(96, 96)
                                fillMode: Image.PreserveAspectCrop
                                clip: true
                                asynchronous: true
                                cache: false
                            }
                            Kirigami.Icon {
                                anchors.fill: parent
                                visible: thumb.status !== Image.Ready
                                source: draft.fmt.attachmentIcon(chip.modelData.kind)
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 0
                            PlasmaComponents.Label {
                                Layout.fillWidth: true
                                text: draft.fmt.attachmentName(chip.modelData)
                                textFormat: Text.PlainText
                                elide: Text.ElideMiddle
                                maximumLineCount: 1
                            }
                            PlasmaComponents.Label {
                                Layout.fillWidth: true
                                text: chip.detail
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                font: Kirigami.Theme.smallFont
                                opacity: 0.75
                            }
                        }
                        Kirigami.Icon {
                            visible: chip.modelData.warning
                            source: "emblem-warning"
                            implicitWidth: Kirigami.Units.iconSizes.small
                            implicitHeight: Kirigami.Units.iconSizes.small
                        }
                        PlasmaComponents.ToolButton {
                            id: remove
                            enabled: !draft.client.draft.sending
                            icon.name: "dialog-close"
                            display: PlasmaComponents.AbstractButton.IconOnly
                            text: i18n("Remove %1", draft.fmt.plain(draft.fmt.attachmentName(chip.modelData)))
                            onClicked: draft.client.removeAttachment(chip.modelData.id)
                            PlasmaComponents.ToolTip { text: i18n("Remove") }
                        }
                    }
                }
            }
        }
    }

    RowLayout {
        visible: draft.suspects.length > 0
        spacing: Kirigami.Units.smallSpacing
        Kirigami.Icon {
            source: "emblem-warning"
            implicitWidth: Kirigami.Units.iconSizes.small
            implicitHeight: Kirigami.Units.iconSizes.small
        }
        PlasmaComponents.Label {
            Layout.fillWidth: true
            text: draft.suspects.length === 1 ? i18n("“%1” seems to contain passwords or keys. Check it before sending.", draft.fmt.attachmentName(draft.suspects[0]))
                : i18n("%1 items seem to contain passwords or keys. Check them before sending.", draft.suspects.length)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font: Kirigami.Theme.smallFont
        }
    }

    RowLayout {
        visible: draft.client.draft.sending
        spacing: Kirigami.Units.smallSpacing
        PlasmaComponents.Label {
            text: i18n("Sending attachments… %1%", Math.round(draft.client.draft.progress * 100))
            font: Kirigami.Theme.smallFont
        }
        PlasmaComponents.ProgressBar {
            Layout.fillWidth: true
            value: draft.client.draft.progress
            Accessible.name: i18n("Sending the attachments")
        }
        PlasmaComponents.ToolButton {
            icon.name: "dialog-cancel"
            text: i18n("Cancel sending")
            onClicked: draft.client.cancelSend()
        }
    }
}
