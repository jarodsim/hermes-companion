import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.extras as PlasmaExtras

/** Recent sessions or, with text in the field, the ones that Hermes finds. */
ColumnLayout {
    id: page

    required property var view
    readonly property string query: field.text.trim()
    readonly property bool searching: query.length >= 2
    readonly property bool hidden: view.client.hides("sessions")

    property var hits: []
    property string error
    /** The search whose result is on the screen. When it differs from `query`, an answer is still to come. */
    property string answered
    readonly property bool waiting: searching && answered !== query

    function search() {
        const wanted = query;
        if (wanted.length < 2 || hidden) {
            return;
        }
        view.client.search(wanted, (problem, found) => {
            // The text changed, or privacy mode was turned on, while Hermes was searching.
            if (wanted !== query || hidden) {
                return;
            }
            if (!problem && !found) {
                delay.restart();  // another instance of the widget searched at the same time
                return;
            }
            error = problem;
            hits = found || [];
            answered = wanted;
        });
    }

    function forget() {
        hits = [];
        error = "";
        answered = "";
    }

    onQueryChanged: {
        view.sessionQuery = field.text;
        if (query.length >= 2) {  // `searching` may not have been recomputed here yet
            delay.restart();
        } else {
            delay.stop();
            forget();
        }
    }
    onHiddenChanged: hidden ? forget() : search()

    spacing: 0

    Timer {
        id: delay
        interval: 350
        onTriggered: page.search()
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.margins: Kirigami.Units.smallSpacing
        spacing: Kirigami.Units.smallSpacing

        PlasmaExtras.SearchField {
            id: field
            Layout.fillWidth: true
            maximumLength: 200
            enabled: page.view.client.online
            placeholderText: i18n("Search conversations…")
            Accessible.name: i18n("Search conversations")
            Component.onCompleted: text = page.view.sessionQuery
            onAccepted: {
                delay.stop();
                page.search();
            }
            Keys.onDownPressed: list.contentItem.forceActiveFocus()
        }
        PlasmaComponents.BusyIndicator {
            visible: page.waiting && !page.error
            implicitWidth: Kirigami.Units.iconSizes.smallMedium
            implicitHeight: Kirigami.Units.iconSizes.smallMedium
            Accessible.name: i18n("Searching…")
        }
    }

    ListPage {
        id: list
        Layout.fillWidth: true
        Layout.fillHeight: true
        view: page.view
        emptyIcon: page.error ? "dialog-warning" : page.searching ? "search" : "view-list-text"
        emptyText: !page.searching ? i18n("No sessions yet") : page.error ? page.view.fmt.plain(page.error)
            : page.waiting ? i18n("Searching…") : i18n("No conversation found")
        model: page.searching ? page.hits : page.view.client.sessions
        delegate: EntryRow {
            required property var modelData
            readonly property var fmt: page.view.fmt
            iconName: modelData.can_send ? "dialog-messages" : "view-visible"
            text: modelData.title
            subtitle: (modelData.snippet !== undefined
                ? [fmt.source(modelData.source), modelData.can_send ? "" : i18n("read-only"), modelData.snippet]
                : [fmt.source(modelData.source), i18np("%1 message", "%1 messages", modelData.messages),
                   i18n("%1 tokens", fmt.compact(modelData.tokens)), modelData.can_send ? "" : i18n("read-only")]).filter(t => t).join(" · ")
            trailing: fmt.ago(modelData.last_active)
            onClicked: page.view.openSession(modelData.id)
        }
    }
}
