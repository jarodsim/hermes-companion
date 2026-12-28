# Changelog

## 1.1.0 (2026-12-27)

- **New logo**, used as the icon of the widget in the panel, in the list of widgets and in KRunner.

## 1.0.0 (2026-12-27)

- **English interface**, with a Brazilian Portuguese translation. The widget and the service follow the language of the
  session. New languages only need one file in `po/`.
- KRunner accepts `hermes sessions text` besides `hermes sessões texto`, whatever the language in use.
- Without the helper service, the widget explains what is missing and links to how to install it.
- The identifier is now `io.github.jarodsim.hermescompanion`. If you have an earlier version, run `./scripts/uninstall.sh` **from
  that version** before installing this one, and add the widget again. Settings and login are kept.
- Code, comments and documentation in English; tests run at every push on GitHub, which also publishes the versions.

## 0.5.0 (2026-12-26)

- **Model in use**: the Chat tab shows the model and provider of the conversation and, if different, the server default.
- **Changing the model in the open chat only**, with search and grouped by provider. The server default, the channels and the
  scheduled jobs do not change, and the change does not call the model.
- Expensive models, or models that train on your data, require your confirmation, with the whole notice from Hermes.
- Privacy mode also covers the model, the list and the notice.
- **Fix**: if the open conversation was deleted on the server, the real-time connection dropped and did not come back. Now the
  widget explains it, keeps in view what it had already read and stays connected. The draft is kept for the new chat.

## 0.4.0 (2026-12-26)

- **Attachments in the chat**: with the button, by dragging to the widget or to the panel icon, or by pasting a copied image or
  file with Ctrl+V. They appear with name, size and a button to remove them, and **only leave the computer when the message is
  sent**, with progress and cancelling.
- **Context**: a button includes the copied text along with the message, without mixing it with what you wrote.
- Warning when a file or text seems to contain passwords or keys.
- Old messages show the name of the attachments, without downloading anything.
- The written text is not lost when switching tabs or when Hermes refuses the message.
- Tab leaves the message field towards the buttons.
- **Fix**: if the reply ended while the connection was down, the chat could stay "in progress" forever.

## 0.3.0 (2026-12-26)

- **Session search**: a field in the Sessions tab that searches message texts, titles and ids.
- **KRunner**: `hermes your question` sends it to Hermes and announces the reply; `hermes sessões texto` finds and opens a
  conversation. Nothing is sent while typing.
- Reply and approval notifications open the conversation with a click.
- The service does not exit while a KRunner question waits for a reply.
- Privacy mode also covers the search, the KRunner items and their notifications.

## 0.2.0 (2026-12-26)

- **Privacy mode**: hides conversations, tasks, sessions, usage, services and account data, in the widget and in notifications,
  without stopping the monitoring. Turned on from the widget, from the menu or with Meta+Shift+H.
- **Detection of screen recording and sharing** on Wayland. It is a heuristic, with the limits described in
  [docs/LIMITATIONS.md](docs/LIMITATIONS.md#privacy-mode); on X11 it does not exist.
- **"Privacy" page** in the settings, to choose what stays visible.
- Detailed notifications already shown are withdrawn when the mode is turned on.
- **Fix in the chat**: when scrolling up, the list jumped back to the end. Now one can reach the top and stay there, with the
  wheel, touchpad, scroll bar or keyboard, even while a reply arrives.

## 0.1.0 (2026-12-26)

First version: compact panel, overview, chat, sessions, scheduled jobs, usage, activity, notifications, login in the browser,
helper service activated by D-Bus, simulated server and tests. Verified with Hermes 1.1.1, Plasma 6.6.7 and Qt 6.10.2.
