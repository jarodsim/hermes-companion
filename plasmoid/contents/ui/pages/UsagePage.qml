import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras

PlasmaComponents.ScrollView {
    id: page

    required property var view
    readonly property var fmt: view.fmt
    readonly property var usage: view.client.usage
    readonly property var totals: usage.totals || ({})

    contentWidth: availableWidth
    PlasmaComponents.ScrollBar.horizontal.policy: PlasmaComponents.ScrollBar.AlwaysOff

    PlasmaExtras.PlaceholderMessage {
        parent: page
        anchors.centerIn: parent
        width: parent.width - Kirigami.Units.gridUnit * 4
        visible: !page.usage.totals
        iconName: "office-chart-bar"
        text: i18n("No usage data")
    }

    ColumnLayout {
        width: page.availableWidth
        visible: !!page.usage.totals
        spacing: Kirigami.Units.smallSpacing

        RowLayout {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            Repeater {
                model: [
                    { label: i18n("Tokens"), value: page.fmt.compact((page.totals.input || 0) + (page.totals.output || 0)) },
                    { label: page.totals.cost && page.totals.cost_is_estimate ? i18n("Estimated cost") : i18n("Cost"), value: page.fmt.cost(page.totals.cost) },
                    { label: i18n("Sessions"), value: page.fmt.compact(page.totals.sessions) },
                    { label: i18n("Calls"), value: page.fmt.compact(page.totals.calls) }
                ]
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    spacing: 0
                    PlasmaExtras.Heading { Layout.fillWidth: true; level: 3; text: modelData.value; textFormat: Text.PlainText }
                    PlasmaComponents.Label { Layout.fillWidth: true; text: modelData.label; font: Kirigami.Theme.smallFont; opacity: 0.75 }
                }
            }
        }

        UsageChart {
            Layout.fillWidth: true
            Layout.leftMargin: Kirigami.Units.largeSpacing
            Layout.rightMargin: Kirigami.Units.largeSpacing
            Layout.preferredHeight: Kirigami.Units.gridUnit * 8
            fmt: page.fmt
            usage: page.usage
        }

        SectionTitle { text: i18n("By model") }
        Repeater {
            model: page.usage.models || []
            EntryRow {
                required property var modelData
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.smallSpacing
                Layout.rightMargin: Kirigami.Units.smallSpacing
                interactive: false
                text: modelData.model || i18n("Unknown model")
                subtitle: i18n("%1 input · %2 output", page.fmt.compact(modelData.input), page.fmt.compact(modelData.output))
                trailing: page.fmt.cost(modelData.cost)
            }
        }
        PlasmaComponents.Label {
            Layout.fillWidth: true
            Layout.margins: Kirigami.Units.largeSpacing
            wrapMode: Text.Wrap
            font: Kirigami.Theme.smallFont
            opacity: 0.75
            text: i18n("Period: %1 days. “n/a” means that Hermes does not know the price of the model, for example with subscriptions.", page.usage.days || 0)
        }
    }
}
