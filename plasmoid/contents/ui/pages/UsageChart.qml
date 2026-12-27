import QtQuick
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

/** Tokens per day: one series, one color. Only the peak has a label; the other values appear in the tooltip. */
Item {
    id: chart

    required property var fmt
    required property var usage

    /** One item per day of the period. Hermes leaves out the days without usage, which become zero here. */
    readonly property var days: {
        const byDay = {}, out = [];
        for (const d of usage.daily || []) {
            byDay[d.day] = d;
        }
        const count = Math.min(usage.days || 30, 60), today = new Date();
        for (let i = count - 1; i >= 0; i--) {
            const date = new Date(today.getFullYear(), today.getMonth(), today.getDate() - i);
            const row = byDay[Qt.formatDate(date, "yyyy-MM-dd")];
            out.push({ date: date, tokens: row ? row.input + row.output : 0, cost: row ? row.cost : 0 });
        }
        return out;
    }
    readonly property real peak: Math.max(1, ...days.map(d => d.tokens))
    readonly property int peakIndex: days.findIndex(d => d.tokens === peak)
    readonly property real slot: width / Math.max(1, days.length)
    property int hovered: -1

    Accessible.role: Accessible.Chart
    Accessible.name: i18n("Tokens per day. Peak: %1", fmt.compact(peak))

    PlasmaComponents.Label {
        id: peakLabel
        visible: chart.peakIndex >= 0
        text: chart.fmt.compact(chart.peak)
        font: Kirigami.Theme.smallFont
        x: Math.max(0, Math.min(chart.width - width, (chart.peakIndex + 0.5) * chart.slot - width / 2))
    }

    Item {
        id: plot
        anchors { left: parent.left; right: parent.right; top: peakLabel.bottom; bottom: axis.top; topMargin: 2; bottomMargin: 2 }

        Repeater {
            model: chart.days.length
            Rectangle {
                required property int index
                readonly property real tokens: chart.days[index]?.tokens ?? 0
                // A 2 px gap between neighboring bars; a small value remains visible.
                x: index * chart.slot + (chart.slot - width) / 2
                width: Math.max(2, Math.min(Kirigami.Units.gridUnit, chart.slot - 2))
                height: tokens ? Math.max(2, plot.height * tokens / chart.peak) : 0
                anchors.bottom: plot.bottom
                topLeftRadius: Math.min(4, width / 2)
                topRightRadius: topLeftRadius
                color: Kirigami.Theme.highlightColor
                opacity: chart.hovered < 0 || chart.hovered === index ? 1 : 0.5
            }
        }
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.bottom }
            height: 1
            color: Qt.alpha(Kirigami.Theme.textColor, 0.2)
        }
    }

    Item {
        id: axis
        anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
        height: first.height
        PlasmaComponents.Label { id: first; text: chart.days.length ? chart.days[0].date.toLocaleDateString(Qt.locale(), "d MMM") : ""; font: Kirigami.Theme.smallFont; opacity: 0.75 }
        PlasmaComponents.Label { anchors.right: parent.right; text: i18n("today"); font: Kirigami.Theme.smallFont; opacity: 0.75 }
    }

    // The sensitive area is the whole column of the day, not only the bar.
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        onPositionChanged: mouse => chart.hovered = Math.max(0, Math.min(chart.days.length - 1, Math.floor(mouse.x / chart.slot)))
        onExited: chart.hovered = -1

        PlasmaComponents.ToolTip {
            readonly property var day: chart.days[chart.hovered]
            visible: !!day
            delay: 0
            x: Math.max(0, Math.min(chart.width - width, (chart.hovered + 0.5) * chart.slot - width / 2))
            y: -height
            text: day ? i18n("%1: %2 tokens, cost %3", day.date.toLocaleDateString(Qt.locale(), "d MMM"), chart.fmt.compact(day.tokens), chart.fmt.cost(day.cost)) : ""
        }
    }
}
