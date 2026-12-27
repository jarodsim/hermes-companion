pragma ComponentBehavior: Bound
import QtQuick
import org.kde.kirigami as Kirigami

/** Texts, icons and colors derived from the state. */
QtObject {
    /** Changes every 30 s only while the interface is in view, so that "2 min ago" does not get old. */
    property real now: Date.now()
    property bool ticking: false
    property Timer _clock: Timer {
        interval: 30000
        repeat: true
        running: ticking
        triggeredOnStart: true
        onTriggered: now = Date.now()
    }

    function ago(ts) {
        if (!ts) {
            return i18n("never");
        }
        const s = Math.max(0, now / 1000 - ts);
        if (s < 60) return i18n("now");
        if (s < 3600) return i18n("%1 min ago", Math.floor(s / 60));
        if (s < 86400) return i18n("%1 h ago", Math.floor(s / 3600));
        if (s < 7 * 86400) return i18np("%1 day ago", "%1 days ago", Math.floor(s / 86400));
        return new Date(ts * 1000).toLocaleDateString(Qt.locale(), Locale.ShortFormat);
    }

    function until(ts) {
        if (!ts) {
            return i18n("no next run");
        }
        const s = ts - now / 1000;
        if (s < 60) return i18n("any moment now");
        if (s < 3600) return i18n("in %1 min", Math.round(s / 60));
        const d = new Date(ts * 1000);
        const time = d.toLocaleTimeString(Qt.locale(), Locale.ShortFormat);
        if (d.toDateString() === new Date(now).toDateString()) return i18n("today at %1", time);
        if (d.toDateString() === new Date(now + 864e5).toDateString()) return i18n("tomorrow at %1", time);
        return i18n("%1 at %2", d.toLocaleDateString(Qt.locale(), Locale.ShortFormat), time);
    }

    function dateTime(ts) {
        return ts ? new Date(ts * 1000).toLocaleString(Qt.locale(), Locale.ShortFormat) : "";
    }

    function compact(n) {
        const steps = [[1e9, v => i18n("%1B", v)], [1e6, v => i18n("%1M", v)], [1e3, v => i18n("%1K", v)]];
        for (const [size, unit] of steps) {
            if (n >= size) {
                return unit(Number(n / size).toLocaleString(Qt.locale(), "f", n / size < 10 ? 1 : 0));
            }
        }
        return Number(n || 0).toLocaleString(Qt.locale(), "f", 0);
    }

    /** Hermes reports 0 when it does not know the price of the model: that is not "free". */
    function cost(usd) {
        if (!usd) {
            return i18n("n/a");
        }
        return usd < 0.01 ? i18n("< US$ 0.01") : "US$ " + Number(usd).toLocaleString(Qt.locale(), "f", 2);
    }

    /**
     * Replies come from a model and may quote third-party pages. An invisible character prevents "<img…" and "![…"
     * from becoming remote images, which would reveal the user's address when loading.
     */
    function safeMarkdown(text) {
        return String(text || "").replace(/</g, "<\u200c").replace(/!\[/g, "!\u200c[");
    }

    /** For components that treat as HTML any text that looks like a tag. */
    function plain(text) {
        return String(text || "").replace(/</g, "<\u200c");
    }

    function bytes(n) {
        const f = (value, unit) => Number(value).toLocaleString(Qt.locale(), "f", value < 10 && unit !== "B" ? 1 : 0) + " " + unit;
        return n < 1024 ? f(n, "B") : n < 1048576 ? f(n / 1024, "KB") : f(n / 1048576, "MB");
    }

    function attachmentIcon(kind) {
        return ({ image: "image-x-generic", text: "edit-paste" })[kind] || "text-x-generic";
    }

    /** Hermes does not always keep the name of the image. */
    function attachmentName(a) {
        return a.kind === "text" ? i18n("Copied text") : a.name || (a.kind === "image" ? i18n("Image") : i18n("File"));
    }

    function modelName(choice) {
        return choice.provider ? i18n("%1 (%2)", choice.model, choice.provider) : choice.model;
    }

    /** What Hermes reported about the model. Without information, nothing: it is not the same as free. */
    function modelDetail(m) {
        const price = v => v === "free" ? i18n("free") : v;
        const known = v => v && v !== "?";
        return [m.default ? i18n("server default") : "",
                m.free ? i18n("free") : known(m.input) && known(m.output) ? i18n("%1 input, %2 output per million tokens", price(m.input), price(m.output)) : "",
                m.context ? i18n("%1 context", compact(m.context)) : ""].filter(t => t).join(" · ");
    }

    function openLink(link) {
        if (/^https?:\/\//i.test(link)) {
            Qt.openUrlExternally(link);
        }
    }

    function source(id) {
        return ({ local: i18n("Local"), tui: i18n("Terminal"), cli: i18n("Terminal"), gui: i18n("Dashboard"), cron: i18n("Scheduled job"),
                  telegram: "Telegram", discord: "Discord", whatsapp: "WhatsApp", slack: "Slack", signal: "Signal", email: i18n("Email") })[id]
            || (id ? id.charAt(0).toUpperCase() + id.slice(1) : i18n("Unknown"));
    }

    // ── states: always icon and text, never color alone ─────────────────────────────────────

    function levelColor(level) {
        return ({ good: Kirigami.Theme.positiveTextColor, warn: Kirigami.Theme.neutralTextColor,
                  bad: Kirigami.Theme.negativeTextColor })[level] || Kirigami.Theme.disabledTextColor;
    }

    function levelIcon(level) {
        return ({ good: "emblem-ok-symbolic", warn: "emblem-warning", bad: "emblem-error" })[level] || "emblem-unavailable";
    }

    /** The other emblems already have their own color and symbol; as a mask they would become a block. */
    function levelMask(level) {
        return level === "good";
    }

    function connectionLevel(c) {
        return ({ online: "good", offline: "bad", error: "bad", starting: "warn", signed_out: "warn" })[c.state] || "none";
    }

    function connectionText(c) {
        return ({
            online: c.live ? i18n("Connected") : i18n("Connected, without real-time updates"),
            offline: i18n("Hermes unreachable"), error: i18n("Configuration error"), starting: i18n("Gateway starting"),
            signed_out: i18n("Not signed in"), unconfigured: i18n("Not configured")
        })[c.state] || i18n("Connecting…");
    }

    function serviceState(state) {
        const s = String(state).toLowerCase();
        const table = {
            good: { ok: i18n("OK"), healthy: i18n("OK"), running: i18n("Running"), connected: i18n("Connected"), ready: i18n("Ready"), builtin: i18n("Built-in memory") },
            warn: { degraded: i18n("Degraded"), starting: i18n("Starting"), connecting: i18n("Connecting"), retrying: i18n("Retrying"),
                    draining: i18n("Shutting down"), needs_setup: i18n("Needs setup"), unavailable: i18n("Unavailable"), warning: i18n("Attention") },
            bad: { error: i18n("Error"), down: i18n("Down"), stopped: i18n("Stopped"), startup_failed: i18n("Failed to start"), fatal: i18n("Failure"),
                   disconnected: i18n("Disconnected"), critical: i18n("Critical"), failed: i18n("Failure") },
            none: { disabled: i18n("Disabled"), paused: i18n("Paused"), not_configured: i18n("Not configured"), unknown: i18n("No information") }
        };
        for (const level in table) {
            if (table[level][s]) {
                return { level: level, text: table[level][s] };
            }
        }
        return { level: "none", text: String(state) || i18n("No information") };
    }

    function runState(status) {
        return ({ ok: { level: "good", text: i18n("Completed") }, success: { level: "good", text: i18n("Completed") },
                  complete: { level: "good", text: i18n("Completed") }, completed: { level: "good", text: i18n("Completed") },
                  error: { level: "bad", text: i18n("Failed") }, failed: { level: "bad", text: i18n("Failed") },
                  timeout: { level: "bad", text: i18n("Timed out") }, interrupted: { level: "warn", text: i18n("Interrupted") },
                  running: { level: "none", text: i18n("Running") } })[status]
            || { level: "none", text: status || i18n("Not run yet") };
    }

    /** Only "watching" is a working detection. Even that is a heuristic. */
    function detectorLevel(p) {
        return ({ watching: "good", unavailable: "bad", unsupported: "warn" })[p.detector] || "none";
    }

    function detectorText(p) {
        switch (p.detector) {
        case "watching":
            return p.capturing ? i18n("Capture in progress") : i18n("Watching. No capture noticed right now");
        case "unavailable":
            return p.detector_error ? i18n("Not working: %1", plain(p.detector_error)) : i18n("Not working");
        case "unsupported":
            return i18n("Impossible in this session: on X11, programs read the screen without telling anyone");
        case "off":
            return i18n("Turned off");
        }
        return i18n("Checking…");
    }

    /** Why the mode is on. */
    function privacyReason(p) {
        if (p.manual) {
            return i18n("Privacy mode is on");
        }
        if (p.capturing) {
            return p.apps.length ? i18n("Screen capture noticed (%1). Data hidden", plain(p.apps.join(", "))) : i18n("Screen capture noticed. Data hidden");
        }
        return i18n("Checking for screen capture. Data hidden");
    }

    /** Worst state between connection and services: that is what the panel icon shows. */
    function overall(client) {
        if (!client.ready || client.connection.state !== "online") {
            return client.ready ? connectionLevel(client.connection) : (client.serviceError ? "bad" : "none");
        }
        if (!client.status.gateway_running) {
            return client.hides("services") ? "good" : "bad";
        }
        return (client.status.platforms || []).some(p => ["bad", "warn"].includes(serviceState(p.state).level)) ? "warn" : "good";
    }
}
