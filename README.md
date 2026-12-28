<img src="plasmoid/contents/icons/io.github.jarodsim.hermescompanion.svg" alt="Logo: a chat bubble with a wing" width="112" align="right">

# Hermes Companion

[Português](README.pt-BR.md) · [KDE Store](https://www.opendesktop.org/p/2385557/) · [Releases](https://github.com/jarodsim/hermes-companion/releases)

Native widget for KDE Plasma 6 that follows a remote [Hermes Agent](https://github.com/NousResearch/hermes-agent)
instance and talks to it, without opening the browser or the terminal.

This is an independent project, not affiliated with Nous Research or KDE.

| Desktop | Chat | Attachments | Privacy | Settings |
|---|---|---|---|---|
| ![Overview](docs/img/en/overview-dark.png) | ![Chat](docs/img/en/chat-dark.png) | ![Attachments](docs/img/en/attachments-dark.png) | ![Privacy mode](docs/img/en/privacy-dark.png) | ![Settings](docs/img/en/settings-light.png) |

*Images made with the simulated server.*

- **In the panel**: an icon with an emblem when there is a problem, work in progress or a question for you to answer. The
  middle button opens the dashboard.
- **Overview**: Gateway, channels, memory (Hindsight), running tasks, upcoming jobs.
- **Chat**: sending, real-time reply, tool in use, stopping, approvals and questions.
- **Model**: shows the model in use and the server default, and changes only the one of the chat; see [below](#model).
- **Attachments and context**: files, images and copied text along with the message; see [below](#attachments-and-context).
- **Session search**: finds an old conversation by text, title or identifier.
- **KRunner**: `hermes your question` in Alt+Space, with the reply as a notification; see [below](#krunner).
- **Sessions, Scheduled jobs, Usage and Activity**: recent sessions, result of each run, tokens and cost per day and per
  model, history.
- **KDE notifications**: Hermes going down and coming back, scheduled jobs, replies and approval requests.
- **Privacy mode**: hides the data while you record or share the screen; see [below](#privacy-mode).

What Hermes does not allow, or was left out on purpose, is in [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## Install

The project has two parts: the widget and a small helper service that talks to Hermes. **Both are needed**, and the script
installs both, for your user only.

Requirements: Plasma 6, Python 3.11 or newer and three packages. On Kubuntu, KDE neon and Debian:

```bash
sudo apt install python3-dbus python3-gi python3-websockets
```

The names vary in other distributions. `websockets` must be version 13 or newer. Tested only on Kubuntu 26.04.

Then, **without sudo**:

```bash
git clone https://github.com/jarodsim/hermes-companion.git
cd hermes-companion
./scripts/install.sh
```

Right click on the panel, choose *Add or Manage Widgets* and look for "Hermes Companion".

| Task | Command |
|---|---|
| Update (keeps settings and login) | `./scripts/update.sh` |
| Remove | `./scripts/uninstall.sh` |
| Remove and erase login, settings and cache | `./scripts/uninstall.sh --purge` |
| Create the packages in `dist/` | `./scripts/package.sh` |

The [KDE Store](https://www.opendesktop.org/p/2385557/) and the `.plasmoid` file have only the interface: run the
script above too. Without the helper service, the widget shows "The helper service did not respond".

## Set up

1. In *Configure… > Connection*, enter the address that you use in the browser to open the dashboard, for example
   `http://100.x.y.z:9119`, and apply.
2. Click **Sign in with the browser** and sign in on the Hermes page. The widget never sees the password.

*Updates and notifications* has the intervals, the statistics period and the notifications. The options apply to all
instances of the widget and are stored in `~/.config/hermes-companion/config.json`.

## Attachments and context

| To include | Do this |
|---|---|
| Files | Click the paper clip, or drag them to the chat or to the panel icon |
| A copied image (screenshot, browser) | Ctrl+V in the message field |
| Files copied in Dolphin | Ctrl+V in the message field |
| Copied text, as context | Clipboard button, next to the paper clip. Ctrl+V still pastes the text into the field |

- **Nothing leaves the computer before you send the message.** Until then, each item can be removed.
- Limits: 10 items per message, 25 MB per image, 16 MB per other file or pasted image and 50,000 characters per copied text.
- While sending there is progress and **Cancel sending**. If something fails, the text and the attachments stay in the widget.
- Hermes receives the name of the file, never the folder it is in.
- A warning appears when something seems to contain passwords or keys. **It is a help, not a guarantee**: check first.
- The files are kept on the Hermes server; see [for how long](docs/LIMITATIONS.md#attachments).

## Model

![Model picker](docs/img/en/model-dark.png)

Above the message field are the model of the chat and, if different, the server default. Click the name to change it: the list
comes from Hermes, by provider, with a search. Price and context only appear when Hermes reports them.

- **The change applies to the open chat only**, also when you reopen it. New chats, channels such as Telegram and scheduled
  jobs stay on the server default, which is changed in the dashboard.
- **Changing does not call the model.** The name on the screen only changes after Hermes confirms.
- If the model is expensive or uses your data for training, Hermes asks for a confirmation. Its notice appears whole, and
  nothing changes without your click on **Use anyway**.
- During a reply the change is refused: wait or stop it. Read-only conversations show the model, without changing it.
- `hermes your question`, in KRunner, opens a new chat, on the default model. **Continue "…"** uses the model of the chat.

## KRunner

![KRunner with a question to Hermes](docs/img/en/krunner-dark.png)

| Type in Alt+Space | What happens when you choose the item |
|---|---|
| `hermes your question` | **New chat** sends the question. **Continue "…"** sends it in the chat open in the widget |
| `hermes sessions text` | Lists the conversations found and opens the chosen one in the widget |

- **Typing sends nothing**: the question only leaves when you choose the item.
- The reply always becomes a notification, with the widget open, closed or not in the panel. With the widget in the panel,
  **Open conversation** shows the whole reply.
- A reply in progress is never interrupted: the new question runs apart and appears in *Sessions*.
- Without a login or a connection nothing is sent, and the question comes back in a notification.
- KRunner keeps what you type in its own history. To avoid that, start with a space.
- To turn it off: *System Settings > Plasma Search*, plugin "Hermes Companion".

## Privacy mode

Hides conversations, tasks, sessions, usage and account data, and makes notifications generic. Hermes keeps working, and
everything reappears when you turn it off.

- **Turning it on and off**: the button at the top of the widget, the right click menu or **Meta+Shift+H** anywhere. To change
  the shortcut: *System Settings > Shortcuts > Hermes Companion*.
- **By itself**: on Wayland, the widget notices most screen recordings and screen sharing and turns the mode on. To see the data
  during one of them, click **Show anyway**.
- **What stays visible**: choose in *Configure… > Privacy*. At first, only the connection status.

> **Automatic detection is a help, not a guarantee.** It does not notice still screenshots (Print key), some recorders or
> anything on X11. Before recording or sharing, turn the mode on yourself. The limits and the tests are in
> [docs/LIMITATIONS.md](docs/LIMITATIONS.md#privacy-mode).

## Security

- **Nothing else needs to be opened on the server**: the widget uses the same port as the dashboard. Keep it reachable only
  through Tailscale or another private network; see [how to check](#check-the-exposure-of-the-server).
- `http://` is only accepted for private or Tailscale addresses. For all others, `https://` is required.
- The refresh token of the login is kept in **KWallet**. The access token stays in memory only. Without KWallet, nothing is
  stored and the login is requested again when the service restarts.
- The service opens no ports. The exception is a receiver on `127.0.0.1` while signing in, for up to 5 minutes.
- The cache (`~/.cache/hermes-companion`, readable by your user only) keeps titles of sessions and scheduled jobs, to show the
  last data without a connection. Messages and search results do not go to the cache, and *Sign out* erases what was read.
- **Attachments**: the service only accepts regular files of this computer, and the clipboard is read only when you paste or
  click the button. Content, path and copied text go neither to the cache nor to the log.
- Images and HTML in replies are not loaded: they would reveal your IP address to third parties.
- **Models**: keys, provider addresses and account consumption that Hermes returns with the list do not leave the service.
- **Monitoring, searching and changing the model do not call the model.** Only sending a message produces a turn, and a message
  repeated after a network failure is not executed twice.

## Architecture

```
 plasmashell                         systemd --user                      server
┌───────────────────────┐  D-Bus   ┌──────────────────────────┐  HTTP   ┌──────────────────┐
│ QML pages             │  (JSON)  │ engine: when to read     │ ──────▶ │ Hermes           │
│   └ HermesClient.qml  │ ◀──────▶ │ chat, notify, auth       │  WS     │ dashboard API    │
└───────────────────────┘          │ hermes, ws, net │ wallet │ ◀─────▶ │ (port 9119)      │
                                   └──────────────────────────┘ events  └──────────────────┘
```

| Folder | Content |
|---|---|
| `plasmoid/` | Interface. Only `HermesClient.qml` knows the service; no page knows Hermes |
| `daemon/hermes_companion/` | Integration: `net` and `hermes` (HTTP), `ws` (events), `auth`, `wallet`, `engine` (schedule, backoff, cache), `chat`, `attach` (what can be attached) and `delivery` (sending), `runner` (KRunner), `notify`, `privacy` (what to hide), `capture` (detection), `shortcut` (global shortcut), `i18n`, `service` (D-Bus) |
| `po/` | Translations |
| `mock/` | Simulated Hermes |
| `packaging/`, `scripts/` | systemd unit, D-Bus activation, installation, tests and versions |
| `docs/` | [Decisions](docs/DECISIONS.md), [Hermes API](docs/HERMES-API.md), [limitations](docs/LIMITATIONS.md) |

The helper service exists because Plasma's QML has no WebSocket client, because several instances of the widget need to share a
login without repeating notifications, and to keep networking out of `plasmashell`. D-Bus starts it when the widget appears, or
when you type `hermes` and some text in KRunner, and it exits 2 minutes after the last use, unless a KRunner question is still
waiting for a reply. Measured at rest, with the simulated server: 39 MB of memory and less than 0.1% of CPU, plus 6 MB for
`pw-dump`, which notices screen captures and only works when something changes in PipeWire.

Hermes tells over the WebSocket when sessions, scheduled jobs or channels change, and only the affected part is read again.
Attachments are sent in chunks: a 25 MB file does not increase the memory of the service. Pasting a 16 MB image takes it to 88 MB
for a moment. Periodic reading covers what produces no event. Repeated failures increase the wait from 5 seconds up to 5 minutes.

## Troubleshooting

The log of the service usually shows the cause:

```bash
journalctl --user -u hermes-companion -n 50
```

| Symptom | What to do |
|---|---|
| "The helper service did not respond" | Run `./scripts/install.sh` again and look at the log above |
| "Hermes unreachable" | Check `tailscale status` and whether the dashboard opens in the browser at the same address |
| "Check the address" | The address is public and uses `http://`. Use the Tailscale one or `https://` |
| The login does not come back to the widget | The browser must run on this computer, since the page returns the login to `127.0.0.1` |
| The login is requested at every restart | KWallet is disabled or was not unlocked. See *System Settings > KWallet* |
| "Connected, without real-time updates" | The WebSocket failed, for example because of a proxy without support for it. Periodic reading continues; sending messages does not |
| Many login attempts refused | Hermes limits them to 10 per minute. Wait a minute |
| The interface did not change after an update | `systemctl --user restart plasma-plasmashell.service` |
| The interface is in the wrong language | Sign out of the session and sign in again after changing the language in *System Settings* |
| "Screen recordings will not be noticed" | On X11 there is no way. On Wayland, check `systemctl --user status pipewire` and whether `pw-dump` is installed (package `pipewire-bin` on Ubuntu) |
| The privacy shortcut does not answer | Another action may use the same key. Choose another one in *System Settings > Shortcuts* |
| Privacy mode turns on without a recording | Some program keeps the capture open, such as the Spectacle window. The widget shows its name |
| KRunner does not show Hermes | Sign out of the session and sign in again. Check whether the plugin is on in *System Settings > Plasma Search* |
| Cost "n/a" | Hermes does not know the price of that model |

### Check the exposure of the server

The dashboard must answer through Tailscale and **not** through the public IP. From a network outside Tailscale (for example,
the phone on mobile data with Tailscale off), open `http://PUBLIC-IP:9119`: it must not load. If it loads, block the port in the
firewall of the provider.

## Contribute

Tests, translations and how a version is published: [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
