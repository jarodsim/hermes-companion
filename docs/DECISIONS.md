# Architectural decisions

Based on the source code of Hermes Agent at commit `4f19896848cf7d09d934ec99c12f1c2e6c7de6ec` (version 1.1.1), read
on 2026-12-26. Developed on Plasma 6.6.7, KDE Frameworks 6.24, Qt 6.10.2 and Python 3.14, on Wayland.

### ADR-1: use the administrative API (dashboard/web app), not the Gateway one

Hermes has two separate HTTP APIs (details in [HERMES-API.md](HERMES-API.md)). The API server of the Gateway (`/v1/*`,
port 8642) is for talking to the agent, but it offers no overview of usage, costs and platforms, requires
`API_SERVER_KEY` and is disabled by default. The administrative one covers everything the widget needs, is already
running for whoever uses the dashboard, and has a login per user. **Nothing else needs to be opened on the server.**

### ADR-2: sign in through the browser (RFC 8252 with PKCE)

The widget never sees the password: it opens the login page of Hermes and receives its own tokens on a loopback
address. This is not only a preference: in the web app, tokens from a cookie login are refused outside the browser, and
only the ones issued by `/auth/native/token` work as `Bearer`. It also covers OAuth providers without extra code.

### ADR-3: a local helper service, in the user's systemd

A QML-only plasmoid does not meet the requirements:

- **WebSocket**: it is the channel for events and chat. `QtWebSockets` for QML is not installed by default.
- **A single connection**: panel and desktop are separate instances; without the service, each one would have its own
  login and polling, and notifications would be duplicated.
- **Isolation**: networking and JSON stay out of `plasmashell`; a failure does not bring the panel down.
- **Credentials**: the tokens stay in one process only, outside QML.

D-Bus activates it when the widget loads or when KRunner queries it (ADR-14): without use, there is no service. It opens
no ports, except for a temporary loopback one while signing in.

### ADR-4: Python with system libraries

`python3-dbus`, `python3-gi` and `python3-websockets` come from the distribution. This avoids compiling a C++ plugin at
each Plasma update, and avoids `pip`.

### ADR-5: events first, polling as a safety net

The WebSocket delivers `sessions.changed`, `cron.changed` and `platforms.changed`. The service only reads again the
section that changed. Sections that nobody is looking at are marked as pending and read when the widget opens.
`/api/sessions` uses ETag (304 response).

### ADR-6: D-Bus between service and interface

It carries JSON in strings: one signal, `Changed(section, json)`, and a few methods. The QML knows no Hermes URL;
`HermesClient.qml` is the only file that knows D-Bus.

### ADR-7: monitoring never calls a model

Monitoring only uses reading routes. The only operation that produces a turn is `prompt.submit`, called only when the
user sends a message. Repetitions after a connection loss carry the same `submission_id`, which Hermes admits only once.
Scheduled jobs are read-only in the widget.

### ADR-8: plain HTTP on private networks only

`http://` is accepted only if **all** the resolved addresses are loopback, private network or Tailscale
(`100.64.0.0/10`, `fd7a:115c:a1e0::/48`), and the connection uses exactly the verified address. For any other
destination, `https://` is mandatory.

### ADR-9: privacy mode filters in the service, not in the interface

With the mode on, the service replaces the hidden data with empty values before publishing them on D-Bus, and the widget
does not even receive them. A new page or a QML error does not reveal them by accident, panel and desktop change
together, and notifications go through the same filter. Only the publication changes: readings, events, chat and history
stay the same.

- Everything starts hidden; the user chooses what stays visible. The connection status always appears.
- When the mode is turned on, notifications already shown that contradict it are withdrawn, also from the history.
- The manual choice is stored and survives restarts. It holds even if writing to disk fails.
- If the detection goes down during a capture, the data stay hidden.

### ADR-10: capture detection through PipeWire, with `pw-dump --monitor`

On Wayland, KWin delivers recording and sharing through a PipeWire node called `kwin-screencast-<target>`. The service
follows the list of nodes through a `pw-dump --monitor` process: it only writes when something changes, so there is no
periodic query. On Ubuntu, the `pipewire-bin` package, which brings it, is already a dependency of PipeWire.

A screen or region counts as soon as the node appears, before anyone reads the video. A window only counts if the
reader is not `plasmashell`, because the task bar thumbnails use the same mechanism.

| Alternative | Why not |
|---|---|
| Signal from KWin or from the portal | There is no public D-Bus signal for the start and end of a capture |
| Plasma's `MediaMonitor` (QML) | Filters by `media.role`, which KWin does not fill in |
| "Do not disturb" mode that the portal turns on | Covers the portal only (Spectacle is left out), can be turned off and does not state the reason in a stable way |
| `zkde_screencast_unstable_v1` | Reserved for authorized KDE programs, and meant for capturing, not for watching |
| WirePlumber through GObject | Would require installing `gir1.2-wp-0.5` |

**This is a heuristic**: it depends on the name that KWin 6.6 gives to the node, which is not a public interface. The
cases that it misses are in [LIMITATIONS.md](LIMITATIONS.md#privacy-mode).

### ADR-11: do not use KWin's exclusion from captures

KWin 6.6 has "Hide from screencast" per window (`excludeFromCapture`). Tested with OBS and Spectacle: the window
disappears from the screen recording, but **stays in the still screenshot**. Besides:

- on the desktop, the widget shares the window with the wallpaper and the icons: excluding it would erase everything;
- in the panel, the popup is a `plasmashell` window without a reliable identification;
- the mark is not stored and, in 6.6.7, there is no window rule for it.

Turning it on would require a KWin script, with access to all windows, for a partial protection. Users can still turn
it on themselves for the settings window of the widget.

### ADR-12: global shortcut through KGlobalAccel, registered by the service

The service registers **Meta+Shift+H** over D-Bus. It works without the widget in view, exists only once no matter how
many instances there are, and can be changed in *System Settings > Shortcuts*. If the combination already has an owner,
KDE refuses it and the action stays without a key: the service takes nobody's shortcut. `uninstall.sh` removes it.

### ADR-13: during a capture, the shortcut never reveals

The shortcut and the button only change the manual mode. During a noticed capture, the data stay hidden even with the
manual mode off; to see them, one must click **Show anyway**, which only holds for the captures in progress. This way,
pressing the shortcut one time too many exposes nothing.

### ADR-14: KRunner talks to the same service, through `org.kde.krunner1`

The service publishes a second object, `/io/github/jarodsim/hermescompanion/Runner`, with the interface of KRunner's D-Bus
runners. The same login, connection and privacy filter apply, without a C++ plugin.

- **The prefix is filtered by KRunner** (`X-Plasma-Runner-Match-Regex`), which only calls the service, and only then
  activates it, with `hermes ` and one more letter. That is why `X-Plasma-API=DBus`: with `DBus2`, KRunner would ask for
  the configuration when opening and would activate the service for nothing.
- The file lives in `~/.local/share/krunner/dbusplugins/`. KRunner only reads it when starting or when the plugin list
  changes. `install.sh` emits the signal of that change (`org.kde.kconfig.notify`): nothing is written to `krunnerrc`
  and nothing restarts.
- While KRunner is open the service does not exit, for up to 10 minutes, so that Enter finds the text of the item.

### ADR-15: typing never sends; a question opens a new chat

`Match` only builds items. Sending happens in `Run`, which KRunner calls when the user chooses the item, and carries the
text of that item, not the last one typed.

- **A new chat is the default**: a one-off question does not inherit the context of another. A second item continues the
  chat of the widget, when it accepts messages and is idle.
- **Searching is another command** (`hermes sessions text`), without a sending item: a hurried Enter during the search
  does not become a question. Questions are not looked up on the server while typing.
- The question uses the *Chat* tab if it is free. With a reply in progress, or a conversation in view, it runs in the
  background, up to 3 at a time, and appears in *Sessions*.
- Opening another conversation in the widget does not drop a KRunner question: it moves to the background.
- The service does not exit with an unanswered question. It gives up after 15 minutes without a connection, and says so.
- The sending is the same as the widget's, with `submission_id`: a connection loss does not run the question twice.

### ADR-16: search is on demand and leaves no trace on disk

The result goes back only to whoever asked, outside the published state and the cache. There is a wait of 350 ms after
the last key, a minimum of 2 letters and one query at a time on the server: when it ends, only the most recent text is
searched. With sessions hidden, the search is not even made; if the mode turns on during the query, the result is
discarded.

### ADR-17: attachments are only transferred when the message is sent

The API would allow transferring as soon as something is attached, which would look faster. We prefer the opposite:
choosing a file by mistake and removing it leaves nothing on the server.

- Only the address of the file goes over D-Bus. The service opens it when sending, checks type and size again and reads
  it in chunks, without keeping it in memory, which is limited to 200 MB.
- The address is opened only after `stat` says that it is a regular file, and checked again once open.
- Sending takes longer than the 25 seconds of a D-Bus call. `Send` returns a code right away, and progress and result
  arrive through the `draft` section of the state, which does not go to the cache.
- **Until the message is submitted, cancelling is safe.** After that, one can only stop the reply.
- If it fails, text and attachments remain. What already arrived is reused for 1 hour, if the file did not change.
- A connection loss after the submission repeats the same `submission_id`, with the same text and the same references:
  neither the turn nor the attachments are repeated. If Hermes refuses it after reconnecting, everything goes back to
  the draft.
- Cancelling closes the socket with the `shutdown` of the base class. The one of `SSLSocket` would remove the cipher
  while another thread is still writing.

### ADR-18: the clipboard is read by QML, and only on request

The `org.kde.kquickcontrolsaddons` module, which comes with Plasma, delivers the original bytes of the image. It
dispenses with a C++ plugin and programs such as `wl-paste`, and the service cannot read the clipboard by itself.

- The object is created when the user pastes or clicks the button, and destroyed right after. Nothing follows what is
  copied, and a test makes sure that only `Copied.qml` knows that module.
- A pasted image is not a file, so its bytes go over D-Bus. The service keeps them in an unnamed file on disk, and not in
  `XDG_RUNTIME_DIR`, which takes up memory. The file is gone once closed, even if the service crashes.
- Ctrl+V with text still pastes text. Only an image or file becomes an attachment: spreadsheets and editors copy text
  and image together, and text is what one expects.

### ADR-19: the draft is sensitive data too

Names, thumbnails and copied text follow the *Conversations* group of privacy mode: the service delivers an empty draft,
and attaching or sending attachments is refused, so that nobody sends what they cannot see. A sending in progress goes
on, without showing anything. A network error mentions the server, and follows the *Account* group.

### ADR-20: change the model in the chat only; the server default stays in the dashboard

The change uses `session.mutate`, whose scope is the session. Changing the default is something else: it writes
`config.yaml` and reaches Telegram, scheduled jobs and conversations without a choice of their own. A picker in a popup
is no place for that, not even with a confirmation: the widget shows the default and says where to change it.

- **The name on the screen is always what the server stated**: the receipt, the event or the session read again. Without
  an answer, the model stays "to be confirmed" until the conversation is read again. The request is not repeated, though
  Hermes would allow it: the person sees what took effect and decides.
- Before asking, the service reads the conversation again. If another interface started a reply, the change is refused
  with an explanation.
- The service only accepts models from the last list delivered, because Hermes would accept a name that does not exist.
- A new chat is created on the server when the model is chosen. Keeping the choice to apply it in the first message would
  make the confirmation request appear in the middle of it, and the screen would show a model that the server had not
  accepted yet.
- **KRunner does not change**: new question, default model; "Continue", the model of the chat.

### ADR-21: the confirmation belongs to what the user read

The confirmation code of Hermes does not leave the service. The interface receives the message and a code of its own,
for a single use, tied to the conversation, the provider and the model. Switching conversations or choosing another model
invalidates it. If something changed on the server, it asks again, and the new message is shown. The focus starts on
"Do not change", so that Enter does not accept.

### ADR-22: the list is on demand, and provider identifiers do not leave the service

The list may make Hermes query providers, so it is only requested when the picker opens, and goes neither to the state nor
to the cache. The server default comes from a route that only reads the settings, every 30 minutes with the widget open.

- The identifier of an unnamed self-hosted server is its address. The interface receives a cryptographic digest instead,
  and texts from the server lose addresses and keys. The confirmation notice is the exception: it goes as it came.
- **Privacy**: the model of the chat, the list and the change follow the *Conversations* group; the server default, the
  *Services* group. With the chat hidden, listing, changing and confirming are refused, also if the mode turns on midway.

### ADR-23: English in the code, one catalogue per language, no gettext tools

Texts are written in English in the code. Each language has one file in `po/`, shared by the interface and the service,
which often use the same texts. `scripts/translations.py` collects the texts, checks them and compiles the catalogue into
the two places where it is read: `contents/locale` of the plasmoid, which Plasma loads by itself, and `locale` next to the
service. It only needs Python: installing does not require the `gettext` package.

- The service follows the language of the user's session. Changing it takes effect after the next login.
- What is sent to Hermes does not depend on the language, except for the "See the attachment." that takes the place of an
  empty message. The mark of copied text is always the same, because the history is read back by it.
- The `sessions` command of KRunner accepts the word in all the languages of `po/`, whatever the language in use.
