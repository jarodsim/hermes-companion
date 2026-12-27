import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

/** Standard row of the lists: state, title, detail and a value on the right. */
PlasmaComponents.ItemDelegate {
    id: row

    property string iconName
    property color iconColor: Kirigami.Theme.textColor
    property bool mask: false
    /** False keeps the place of the icon, so that the texts of a list stay aligned. */
    property bool iconShown: true
    property string subtitle
    property string trailing
    property bool interactive: true

    width: ListView.view ? ListView.view.width - ListView.view.leftMargin - ListView.view.rightMargin : implicitWidth
    hoverEnabled: interactive
    focusPolicy: interactive ? Qt.StrongFocus : Qt.NoFocus
    Accessible.name: [text, subtitle, trailing].filter(t => t).join(", ")

    contentItem: RowLayout {
        spacing: Kirigami.Units.smallSpacing * 2

        Kirigami.Icon {
            visible: !!row.iconName
            source: row.iconName
            color: row.iconColor
            isMask: row.mask
            opacity: row.iconShown ? 1 : 0
            implicitWidth: Kirigami.Units.iconSizes.small
            implicitHeight: Kirigami.Units.iconSizes.small
        }
        ColumnLayout {
            spacing: 0
            Layout.fillWidth: true
            PlasmaComponents.Label {
                Layout.fillWidth: true
                text: row.text
                textFormat: Text.PlainText
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            PlasmaComponents.Label {
                Layout.fillWidth: true
                visible: !!row.subtitle
                text: row.subtitle
                textFormat: Text.PlainText
                elide: Text.ElideRight
                maximumLineCount: 1
                font: Kirigami.Theme.smallFont
                opacity: 0.75
            }
        }
        PlasmaComponents.Label {
            visible: !!row.trailing
            text: row.trailing
            textFormat: Text.PlainText
            font: Kirigami.Theme.smallFont
            opacity: 0.75
        }
    }
}
