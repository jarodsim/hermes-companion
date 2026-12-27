import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents

ListPage {
    id: page

    property string openJob: ""
    property var runs: []
    property string runsError: ""
    property bool loading: false

    function toggle(id) {
        openJob = openJob === id ? "" : id;
        runs = [];
        runsError = "";
        loading = !!openJob;
        if (openJob) {
            view.client.jobRuns(id, (error, rows) => {
                if (openJob === id) {
                    loading = false;
                    runsError = error;
                    runs = rows || [];
                }
            });
        }
    }

    emptyIcon: "chronometer"
    emptyText: i18n("No scheduled jobs")
    model: view.client.cron
    delegate: Column {
        id: job
        required property var modelData
        readonly property bool open: page.openJob === modelData.id
        readonly property var info: page.view.fmt.runState(modelData.running ? "running" : modelData.last_status)
        width: ListView.view.width - ListView.view.leftMargin - ListView.view.rightMargin

        EntryRow {
            width: parent.width
            iconName: !job.modelData.enabled ? "media-playback-pause" : job.info.level === "none" ? "chronometer" : page.view.fmt.levelIcon(job.info.level)
            mask: job.modelData.enabled && job.info.level === "good"
            iconColor: page.view.fmt.levelColor(job.info.level)
            text: job.modelData.name
            subtitle: [job.modelData.schedule, job.info.text + (job.modelData.last_run ? " " + page.view.fmt.ago(job.modelData.last_run) : "")].filter(t => t).join(" · ")
            trailing: job.modelData.enabled ? page.view.fmt.until(job.modelData.next_run) : i18n("paused")
            highlighted: job.open
            onClicked: page.toggle(job.modelData.id)
        }

        Column {
            visible: job.open
            x: Kirigami.Units.gridUnit * 1.5
            width: parent.width - x

            PlasmaComponents.Label {
                width: parent.width
                visible: !!text
                text: job.modelData.last_error || page.runsError
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: Kirigami.Theme.negativeTextColor
            }
            PlasmaComponents.BusyIndicator { visible: page.loading; running: visible }
            PlasmaComponents.Label {
                visible: job.open && !page.loading && !page.runsError && !page.runs.length
                text: i18n("No runs recorded")
                opacity: 0.75
            }
            Repeater {
                model: job.open ? page.runs : []
                EntryRow {
                    required property var modelData
                    readonly property var info: page.view.fmt.runState(modelData.status)
                    width: parent.width
                    iconName: info.level === "none" ? "chronometer" : page.view.fmt.levelIcon(info.level)
                    mask: info.level === "good"
                    iconColor: page.view.fmt.levelColor(info.level)
                    text: modelData.status ? info.text : i18n("Ran")
                    subtitle: modelData.preview || (modelData.ended && modelData.started ? i18n("took %1 s", Math.max(0, Math.round(modelData.ended - modelData.started))) : "")
                    trailing: page.view.fmt.dateTime(modelData.started)
                    interactive: !!modelData.session_id
                    onClicked: if (interactive) page.view.openSession(modelData.session_id)
                }
            }
        }
    }
}
