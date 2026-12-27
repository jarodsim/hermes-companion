import QtQuick
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

/** A row that takes the place of hidden data, so that "hidden" does not look like "empty". */
PlasmaComponents.Label {
    leftPadding: Kirigami.Units.largeSpacing
    text: i18n("Hidden by privacy mode")
    font.italic: true
    opacity: 0.75
    elide: Text.ElideRight
}
