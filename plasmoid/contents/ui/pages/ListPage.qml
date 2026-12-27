import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras

/** Scrollable list with a message for when it is empty. */
PlasmaComponents.ScrollView {
    id: page

    required property var view
    property alias model: list.model
    property alias delegate: list.delegate
    property alias listHeader: list.header
    property string emptyText
    property string emptyIcon

    PlasmaComponents.ScrollBar.horizontal.policy: PlasmaComponents.ScrollBar.AlwaysOff

    contentItem: ListView {
        id: list
        clip: true
        topMargin: Kirigami.Units.smallSpacing
        bottomMargin: Kirigami.Units.smallSpacing
        leftMargin: Kirigami.Units.smallSpacing
        rightMargin: Kirigami.Units.smallSpacing
        boundsBehavior: Flickable.StopAtBounds
        keyNavigationEnabled: true
        activeFocusOnTab: true

        PlasmaExtras.PlaceholderMessage {
            anchors.centerIn: parent
            width: parent.width - Kirigami.Units.gridUnit * 4
            visible: list.count === 0 && !!page.emptyText
            iconName: page.emptyIcon
            text: page.emptyText
        }
    }
}
