import QtQuick
import org.kde.plasma.workspace.dbus as DBus

/**
 * The only part of the interface that knows the helper service. The service sends each section ready to use, in JSON;
 * the pages only read the properties below and call the functions.
 */
Item {
    id: client

    /** Whether the user is seeing the data. It defines how often the service queries Hermes. */
    property bool watching: false

    /** "" when the service answers; otherwise, why it does not. */
    property string serviceError: ""
    property bool ready: false

    property var connection: ({ state: "connecting", error: "", live: false, user: "", last_ok: 0, retry_at: 0, wallet: true, login: "" })
    property var status: ({})
    property var memory: ({})
    property var sessions: []
    property var tasks: []
    property var cron: []
    property var usage: ({})
    /** The server default model. The one of the open chat is in `chat`. */
    property var model: ({ model: "", provider: "" })
    property var activity: []
    property var chat: ({ session_id: "", title: "", messages: [], running: false, partial: "", activity: "", prompt: null, error: "", can_send: true, gone: false, unconfirmed: false, model: "", provider: "" })
    /** What goes with the next message. It stays in the service: it holds for all instances of the widget. */
    property var draft: ({ items: [], sending: false, progress: 0, outcome: { id: "", error: "", text: "" }, limits: { items: 10, paste: 0, text: 0 } })
    /**
     * The text not sent yet. Kept here so that it stays in the field when switching tabs and if the sending fails.
     */
    property string draftText: ""
    property string draftError: ""
    property var config: ({ url: "" })
    /** The service already delivers empty what is hidden; `hidden` tells why it is empty. */
    property var privacy: ({ active: false, manual: false, auto: true, capturing: false, detector: "", detector_error: "", hidden: [], shortcut: "", apps: [] })

    /**
     * The user chose a conversation in KRunner or in a notification: it is already the current one and must come into
     * view.
     */
    signal showChat()
    /** Hermes accepted the message written here. */
    signal sent()

    readonly property bool online: ready && connection.state === "online"

    readonly property string _service: "io.github.jarodsim.hermescompanion.Daemon"
    readonly property string _path: "/io/github/jarodsim/hermescompanion/Daemon"
    readonly property string _iface: "io.github.jarodsim.hermescompanion.Daemon1"
    readonly property string _instance: Math.random().toString(36).slice(2)
    property int _failures: 0
    property string _outcome: ""
    property string _sending: ""

    /** Groups: account, services, tasks, sessions, chat, usage. */
    function hides(group) { return privacy.hidden.includes(group); }

    function togglePrivacy(done) { _call("TogglePrivacy", [], done); }
    function showDuringCapture(done) { _call("ShowDuringCapture", [], done); }
    function refresh() { _call("Refresh", []); }
    function configure(changes, done) { _call("Configure", [new DBus.string(JSON.stringify(changes))], done); }
    function signOut(done) { _call("SignOut", [], done); }

    /**
     * Sends the text and the attachments. The text only goes away once accepted: with attachments, `draft.outcome`
     * tells.
     */
    function send() {
        const text = draftText.trim();
        draftError = "";
        _sending = text;
        _call("Send", [new DBus.string(text)], (error, token) => {
            draftError = error;
            if (!error && !token) {
                _accepted();
            }
        });
    }
    function cancelSend() { _call("CancelSend", [], error => draftError = error || draftError); }

    function _accepted() {
        if (draftText.trim() === _sending) {
            draftText = "";
        }
        sent();
    }

    function _finished(outcome) {
        if (!outcome.id || outcome.id === _outcome) {
            return;
        }
        const news = _outcome !== "";
        _outcome = outcome.id;
        if (outcome.error) {
            draftError = outcome.error;
            draftText = draftText || outcome.text;
        } else if (news || _sending) {
            _accepted();
        }
    }

    readonly property bool canAttach: online && chat.can_send && !draft.sending && !hides("chat")

    /**
     * The service receives only the addresses, reads the files when sending and refuses what is not a regular file.
     */
    function addFiles(urls) {
        _call("AddFiles", [new DBus.string(JSON.stringify(Array.from(urls, String)))], error => draftError = error);
    }
    function removeAttachment(id) { _call("RemoveAttachment", [new DBus.string(id)], error => draftError = error); }

    /** Reads the clipboard once. Returns whether it took care of it; `textToo` includes copied text as context. */
    function addCopied(textToo) {
        const component = Qt.createComponent("Copied.qml");
        const copied = component.status === Component.Ready ? component.createObject(client) : null;
        if (!copied) {
            console.warn(component.errorString());
            draftError = textToo ? i18n("The clipboard could not be read") : "";
            return false;
        }
        const files = copied.files();
        let handled = true;
        if (files.length) {
            addFiles(files);
        } else if (copied.hasText) {
            handled = textToo;
            if (textToo) {
                _addText(copied.text(), copied.secret);
            }
        } else if (copied.hasImage) {
            _addImage(copied.image());
        } else {
            handled = textToo;
            draftError = textToo ? i18n("There is no copied text, image or file") : "";
        }
        copied.destroy();
        return handled;
    }
    function _addText(text, secret) {
        if (text.length > draft.limits.text * 2) {  // the service counts characters; here an emoji counts as two
            draftError = i18n("The copied text is too large. Save it to a file and attach the file");
            return;
        }
        _call("AddText", [new DBus.string(text), new DBus.bool(secret)], error => draftError = error);
    }
    function _addImage(bytes) {
        if (!bytes) {
            draftError = i18n("The copied image could not be read");
        } else if (bytes.byteLength > draft.limits.paste) {
            draftError = i18n("The copied image is larger than %1. Save it to a file and attach the file", Math.floor(draft.limits.paste / 1048576) + " MB");
        } else {
            _call("AddImage", [bytes], error => draftError = error, "(ay)");
        }
    }

    function interrupt(done) { _call("Interrupt", [], done); }
    function answer(promptId, value, done) { _call("Answer", [new DBus.string(promptId), new DBus.string(value)], done); }
    function newChat(done) { _call("NewChat", [], done); }
    /** `done(error, hits)`: `hits` is null if the service already received another search. */
    function search(query, done) { _call("Search", [new DBus.string(query)], done); }
    function openSession(id, done) { _call("OpenSession", [new DBus.string(id)], done); }
    /** `done(error, providers)`. Queries Hermes: only when the user opens the picker. */
    function models(done) { _call("Models", [], done); }
    /**
     * `done(error, { status, … })`: with `status` "confirm", nothing changed and only `confirmModel(code)` makes the
     * change.
     */
    function setModel(provider, model, done) { _call("SetModel", [new DBus.string(provider), new DBus.string(model)], done); }
    function confirmModel(code, done) { _call("ConfirmModel", [new DBus.string(code)], done); }
    function jobRuns(id, done) { _call("JobRuns", [new DBus.string(id)], done); }

    /** The password is typed in the page of Hermes itself: neither the widget nor the service sees it. */
    function signIn(done) {
        _call("SignIn", [], (error, url) => {
            if (!error && /^https?:\/\//.test(url)) {
                Qt.openUrlExternally(url);
            }
            if (done) {
                done(error);
            }
        });
    }

    function openDashboard() {
        if (/^https?:\/\//.test(config.url)) {
            Qt.openUrlExternally(config.url);
        }
    }

    /** `done(error, value)`: `error` is "" when it worked. */
    function _call(member, args, done, signature) {
        const finish = done || (() => {});
        const message = { service: _service, path: _path, iface: _iface, member: member, arguments: args };
        if (signature) {
            message.signature = signature;
        }
        DBus.SessionBus.asyncCall(message, reply => {
            let data;
            try {
                data = JSON.parse(String(reply.value));
            } catch (e) {
                finish(i18n("Invalid response from the helper service"));
                return;
            }
            finish(data.ok ? "" : (data.error || i18n("Unknown error")), data.value);
        }, reply => {
            finish(String(reply?.error?.message || i18n("The helper service did not respond")));
        });
    }

    function _attach() {
        retry.stop();
        _call("Attach", [new DBus.string(_instance), new DBus.bool(watching)], (error, state) => {
            if (error) {
                // E.g. service not installed. Tries again more and more slowly.
                _failures += 1;
                ready = false;
                serviceError = error;
                retry.interval = Math.min(300, 5 * Math.pow(2, _failures - 1)) * 1000;
                retry.start();
                return;
            }
            _failures = 0;
            serviceError = "";
            for (const section in state) {
                _apply(section, state[section]);
            }
            ready = true;
        });
    }

    function _apply(section, value) {
        if (["connection", "status", "memory", "sessions", "tasks", "cron", "usage", "model", "activity", "chat", "draft", "config", "privacy"].includes(section)) {
            client[section] = section === "model" && !value.model ? { model: "", provider: "" } : value;
            if (section === "draft") {
                _finished(value.outcome);
            }
        }
    }

    onWatchingChanged: _attach()
    Component.onCompleted: _attach()
    Component.onDestruction: DBus.SessionBus.asyncCall({
        service: _service, path: _path, iface: _iface, member: "Detach", arguments: [new DBus.string(_instance)]
    })

    Timer {
        id: retry
        onTriggered: client._attach()
    }

    DBus.SignalWatcher {
        busType: DBus.BusType.Session
        service: client._service
        path: client._path
        iface: client._iface

        function dbusChanged(section, value) {
            client._apply(String(section), JSON.parse(String(value)));
        }

        function dbusShowChat() {
            client.showChat();
        }
    }

    DBus.DBusServiceWatcher {
        busType: DBus.BusType.Session
        watchedService: client._service
        // The service restarted or went down: calling Attach activates it again and recovers the state.
        onRegisteredChanged: {
            if (!registered && client.ready) {
                client.ready = false;
                retry.interval = 1000;
                retry.start();
            }
        }
    }
}
