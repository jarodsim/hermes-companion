import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

ColumnLayout {
    id: page

    required property var view
    readonly property var client: view.client
    readonly property var fmt: view.fmt
    readonly property var totals: client.usage.totals || null

    /** Everything that Hermes reports about itself, in a single list. */
    readonly property var services: {
        const s = client.status, out = [];
        if (s.version === undefined) {
            return out;
        }
        out.push({ name: "Gateway", state: s.gateway_state || (s.gateway_running ? "running" : "stopped"), detail: "" });
        for (const p of s.platforms || []) {
            out.push({ name: fmt.source(p.id), state: p.state, detail: p.error });
        }
        if (client.memory.status) {
            out.push({ name: client.memory.active ? i18n("Memory (%1)", client.memory.active) : i18n("Memory"), state: client.memory.status, detail: "" });
        }
        for (const id in s.components || {}) {
            if (id !== "gateway" && fmt.serviceState(s.components[id]).level !== "good") {
                out.push({ name: id, state: s.components[id], detail: "" });
            }
        }
        if (["warning", "critical"].includes(s.disk_pressure)) {
            out.push({ name: i18n("Server disk"), state: s.disk_pressure, detail: s.disk_used_percent ? i18n("%1% used", Math.round(s.disk_used_percent)) : "" });
        }
        if (["warning", "critical"].includes(s.memory_pressure)) {
            out.push({ name: i18n("Server RAM"), state: s.memory_pressure, detail: "" });
        }
        return out;
    }

    spacing: 0

    PlasmaComponents.ScrollView {
        id: scroll
        Layout.fillWidth: true
        Layout.fillHeight: true
        contentWidth: availableWidth
        PlasmaComponents.ScrollBar.horizontal.policy: PlasmaComponents.ScrollBar.AlwaysOff

        ColumnLayout {
            width: scroll.availableWidth
            spacing: 0

            SectionTitle { text: i18n("Services") }
            PrivateNote { visible: page.client.hides("services"); Layout.fillWidth: true }
            GridLayout {
                visible: page.services.length > 0
                columns: 2
                columnSpacing: Kirigami.Units.largeSpacing
                rowSpacing: Kirigami.Units.smallSpacing
                Layout.fillWidth: true
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.rightMargin: Kirigami.Units.largeSpacing
                Layout.topMargin: Kirigami.Units.smallSpacing

                Repeater {
                    model: page.services
                    RowLayout {
                        id: service
                        required property var modelData
                        readonly property var info: page.fmt.serviceState(modelData.state)
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        spacing: Kirigami.Units.smallSpacing

                        Kirigami.Icon {
                            source: page.fmt.levelIcon(service.info.level)
                            color: page.fmt.levelColor(service.info.level)
                            isMask: page.fmt.levelMask(service.info.level)
                            implicitWidth: Kirigami.Units.iconSizes.small
                            implicitHeight: Kirigami.Units.iconSizes.small
                        }
                        PlasmaComponents.Label {
                            Layout.fillWidth: true
                            text: service.modelData.name
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                        }
                        PlasmaComponents.Label {
                            text: service.info.text
                            textFormat: Text.PlainText
                            font: Kirigami.Theme.smallFont
                            opacity: 0.75
                        }
                        HoverHandler { id: hover }
                        PlasmaComponents.ToolTip { visible: hover.hovered && !!service.modelData.detail; text: page.fmt.plain(service.modelData.detail) }
                    }
                }
            }

            SectionTitle { text: i18n("Running"); Layout.topMargin: Kirigami.Units.largeSpacing }
            PrivateNote { visible: page.client.hides("tasks"); Layout.fillWidth: true }
            PlasmaComponents.Label {
                visible: !page.client.tasks.length && !page.client.hides("tasks")
                Layout.leftMargin: Kirigami.Units.largeSpacing
                text: page.client.connection.live ? i18n("Nothing running right now") : i18n("Available when the real-time connection returns")
                opacity: 0.75
            }
            Repeater {
                model: page.client.tasks.slice(0, 5)
                EntryRow {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.leftMargin: Kirigami.Units.smallSpacing
                    Layout.rightMargin: Kirigami.Units.smallSpacing
                    iconName: modelData.source === "cron" ? "chronometer" : "system-run"
                    text: modelData.title
                    subtitle: page.fmt.source(modelData.source)
                    trailing: page.fmt.ago(modelData.since)
                    interactive: modelData.source !== "cron" && !!modelData.id
                    onClicked: if (interactive) page.view.openSession(modelData.id)
                }
            }

            SectionTitle { text: i18n("Upcoming jobs"); Layout.topMargin: Kirigami.Units.largeSpacing }
            PrivateNote { visible: page.client.hides("tasks"); Layout.fillWidth: true }
            PlasmaComponents.Label {
                visible: !upcoming.count && !page.client.hides("tasks")
                Layout.leftMargin: Kirigami.Units.largeSpacing
                text: i18n("No active scheduled jobs")
                opacity: 0.75
            }
            Repeater {
                id: upcoming
                model: page.client.cron.filter(j => j.enabled).slice(0, 3)
                EntryRow {
                    required property var modelData
                    readonly property var info: page.fmt.runState(modelData.running ? "running" : modelData.last_status)
                    Layout.fillWidth: true
                    Layout.leftMargin: Kirigami.Units.smallSpacing
                    Layout.rightMargin: Kirigami.Units.smallSpacing
                    iconName: info.level === "none" ? "chronometer" : page.fmt.levelIcon(info.level)
                    mask: info.level === "good"
                    iconColor: page.fmt.levelColor(info.level)
                    text: modelData.name
                    subtitle: modelData.last_run ? i18n("Last: %1, %2", info.text.toLowerCase(), page.fmt.ago(modelData.last_run)) : info.text
                    trailing: page.fmt.until(modelData.next_run)
                    interactive: false
                }
            }

            SectionTitle { text: i18n("Recent sessions"); Layout.topMargin: Kirigami.Units.largeSpacing }
            PrivateNote { visible: page.client.hides("sessions"); Layout.fillWidth: true }
            Repeater {
                model: page.client.sessions.slice(0, 4)
                EntryRow {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.leftMargin: Kirigami.Units.smallSpacing
                    Layout.rightMargin: Kirigami.Units.smallSpacing
                    text: modelData.title
                    subtitle: page.fmt.source(modelData.source)
                    trailing: page.fmt.ago(modelData.last_active)
                    onClicked: page.view.openSession(modelData.id)
                }
            }

            SectionTitle { visible: page.client.hides("usage"); text: i18n("Usage"); Layout.topMargin: Kirigami.Units.largeSpacing }
            PrivateNote { visible: page.client.hides("usage"); Layout.fillWidth: true; Layout.bottomMargin: Kirigami.Units.largeSpacing }
            SectionTitle { visible: !!page.totals; text: i18np("Usage in the last day", "Usage in the last %1 days", page.client.usage.days || 30); Layout.topMargin: Kirigami.Units.largeSpacing }
            PlasmaComponents.Label {
                visible: !!page.totals
                Layout.leftMargin: Kirigami.Units.largeSpacing
                Layout.bottomMargin: Kirigami.Units.largeSpacing
                text: !page.totals ? "" : i18n("%1 tokens · cost %2", page.fmt.compact(page.totals.input + page.totals.output),
                    page.fmt.cost(page.totals.cost) + (page.totals.cost && page.totals.cost_is_estimate ? i18n(" (estimated)") : ""))
            }
        }
    }

    // The draft is content too: it leaves the screen with the mode on, without being lost.
    Kirigami.Separator { Layout.fillWidth: true; visible: composer.visible }
    Composer {
        id: composer
        visible: !page.client.hides("chat")
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        client: page.client
        fmt: page.fmt
        onPickFiles: page.view.pickFiles()
    }
    Connections {
        target: page.client
        function onSent() { page.view.showChat(); }
    }
    PlasmaComponents.Label {
        visible: !!composer.error && composer.visible
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        text: composer.error
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        color: Kirigami.Theme.negativeTextColor
    }
}
