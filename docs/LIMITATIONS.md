# Limitations of the integration

Verified on Hermes 1.1.1, commit `4f198968`.

## From Hermes

| Wanted | What exists | What the widget does |
|---|---|---|
| Hindsight status | `/api/memory` reports the active provider and whether it is configured and available, without testing the Hindsight server at each reading | Shows that status. A momentary outage of Hindsight may not appear |
| Activity history | There is no route for it | Builds the history from what it observes: sessions, runs, outages and replies. It keeps 150 items, and what happened while the widget was off may be missing |
| Costs | 0 when the price of the model is unknown | Shows "n/a", never "free". The others are estimates from Hermes, except when it reports the amount charged |
| Running tasks | `session.list` with `scope: live`, over the WebSocket only. Running scheduled jobs are deduced from the firing claim, valid for 5 minutes | Without real time, the list is empty, with a notice. A scheduled job longer than 5 minutes may leave the list before ending |
| Status without a login | `/api/status` answers with fewer fields | Shows only the basics until the login |

The widget depends on the internal API of the dashboard, which has no stability guarantee. A Hermes update may change it. A
missing route affects only its section.

## Design decisions

- **Channels and scheduled jobs are read-only.** Writing in a Telegram conversation from the widget would mix the channels.
  Creating, pausing or firing scheduled jobs remains in the dashboard.
- **Approvals only for conversations opened in the widget**: allow once, allow in this chat or deny. "Always allow" creates a
  permanent rule on the server, and is left to the dashboard.
- **Requests for passwords (sudo) and secrets** from the agent are refused right away: these data should not go through a
  widget.
- **Conversation deleted elsewhere**: the widget only notices it at the next reconnection, at the next message or when
  changing the model. What was already read stays in view until you start a new chat.
- **One chat at a time** in the widget, shared by all instances. KRunner questions may run apart.
- **The API server of the Gateway (port 8642) is not used.** It does not have the data of the dashboard.
- **Without a loaded widget there are no notifications**, since the service exits. The exception is the reply to a KRunner
  question.
- **On the desktop the widget counts as open**, and checks the status at the shorter interval.
- **Languages: English and Brazilian Portuguese.** The language is the one of the session. A change in System Settings takes
  effect after the next login.

## Model

- **The server default cannot be changed from the widget.** It also affects Telegram, scheduled jobs and conversations
  without a choice of their own. Change it in the dashboard.
- **Choosing a model before the first message creates the conversation on the server**, still empty: that is where Hermes
  keeps the choice. If you give up, it stays there until Hermes cleans up. The widget does not show empty conversations.
- The list only has the providers configured in Hermes and the models that it does not mark as unavailable or at their
  limit. A model from the catalogue may still fail when used: Hermes accepts the change without testing it.
- **An unnamed self-hosted server** (`provider: custom`) appears as "custom", because its name would be the address. If
  there is also a provider with a name, Hermes may apply the model in that one. The widget compares and tells you.
- The expensive model notice is written by Hermes, in English, and depends on it knowing the price. Without a price, there is
  no notice.
- The server default is read again every 30 minutes with the widget open and whenever the list is opened.
- In read-only conversations only the name of the model appears, without the provider: the session list does not report it.
- If the connection is lost in the middle of the change, the widget does not repeat it. It reads the conversation again and
  shows what took effect.

## Attachments

| | Limit of the widget | Limit of Hermes |
|---|---|---|
| Items per message, counting copied texts | 10 | 10 images; files, no known limit |
| PNG, JPEG, GIF or WebP image | 25 MB | 25 MB |
| Other file | 16 MB | 16 MB |
| Pasted image | 16 MB | 25 MB |
| Copied text | 50,000 characters | Depends on the model |

- **What was sent stays on the server.** Hermes deletes received images after 24 hours and the arrival copy of files after 7
  days. The copy linked to the conversation, in `attachments/`, is not deleted by itself: we found no cleanup for it. The
  widget has no way to delete it.
- A cancelled or failed sending may leave the arrival copy on the server, which follows the periods above. If it stops at the
  moment between linking the file and sending the message, the copy in `attachments/` is also left.
- **Pasting a large image freezes the panel for a moment**: it goes whole through `plasmashell`, about 1 second for 18 MB.
  Hence the lower limit. Files do not go through it.
- Other image formats (SVG, BMP, AVIF, HEIC) go as files, and the model does not see them as images. When copied without
  being a file, they are refused.
- If the model does not see images, Hermes describes them with another model, when one is configured.
- **The warning about passwords and keys is a heuristic**: it looks at the name, the folder and only the beginning of the
  file. It does not open archives or documents.
- Folders, devices, broken links, empty files and internet addresses are refused.
- The name goes without accents, because Hermes would replace each accented letter with a dash.
- In an old conversation only the name of the attachment appears. Hermes does not always keep the name of the image: in that
  case, "Image".
- Attachments not sent yet are only in the memory of the service. Restarting the service or the computer discards them. A
  pasted image is in a temporary unnamed file, which is gone with it.
- On `hermes serve`, which does not have the file route, files go over the WebSocket. On a slow network, a large file may bring
  that connection down. The web app does not have this problem.

## Search and KRunner

- **The KRunner history belongs to KRunner.** What is typed is kept in `~/.local/share/krunnerstaterc` and comes back as a
  suggestion, even with privacy mode on. Starting with a space, or turning the history off in the KRunner settings, avoids
  this.
- The text in the KRunner field appears while it is typed. Privacy mode only hides the Hermes items.
- The notification shows up to 1,000 characters, without formatting. The whole reply is in the conversation.
- "Open conversation" needs the widget in the panel or on the desktop. So does the notification of an approval request:
  without the widget, answer from the dashboard.
- An approval request from a question in the background arrives as a notification, but does not change the panel icon.
- If the Plasma session ends before the reply, there is no notification. The reply is in *Sessions*.
- After uninstalling, KRunner only forgets Hermes at the next login. Until then, `hermes …` shows nothing.
- Questions that start with "session" or "sessions" (or "sessão", "sessões") are treated as a search.

## Privacy mode

The mode reduces accidental exposure. **Automatic detection is a heuristic, not a guarantee.** Before recording or sharing,
turn the mode on yourself.

### What is certain and what is a heuristic

| | Behavior |
|---|---|
| **Certain**, with the mode on | The service does not send the hidden data to the widget or to notifications. This holds for any capture, on Wayland or X11, including a photo of the screen |
| **Certain**, but out of reach | What was already captured, or copied to another program, cannot be taken back |
| **Heuristic** | Noticing that a capture started and turning the mode on by itself |
| **Heuristic** | The name of the program in the notice ("obs", "chrome"): it is what the program states about itself |

The mode only covers Hermes Companion. The dashboard in the browser, the terminal and the notifications of other programs stay
visible. With the mode on one can still see that the widget exists, whether it is connected and whether a question is waiting.
The titles cached on disk do not change either.

### What the detection does not notice

- **Still screenshots** (Print key, Spectacle): they are instantaneous and leave no sign that another program can read.
- Recorders that read directly from the graphics card (KMS), such as gpu-screen-recorder in some modes.
- Capture cards, cameras and remote access outside KWin.
- **The first moments.** The service reacts after the capture starts. In the tests no frame came out with data, but a busy
  computer may take longer.
- Captures when PipeWire is stopped or when a new KWin version changes the internal name in use. In the first case, the
  widget says that the detection is unavailable. In the second, there is no way to know.

It may also turn the mode on without need: the screen picker of the portal already makes a preview, and Spectacle keeps the
capture open until its window is closed. After the end, the mode takes 3 seconds to turn off.

### X11 and Wayland

| | Wayland (KWin) | X11 |
|---|---|---|
| Who can read the screen | Only through KWin, usually after an authorization | Any program of the session, without asking |
| Sign of a recording | PipeWire node created by KWin | None: reading the screen is an ordinary operation |
| Automatic detection | Yes, with the limits above | **Does not exist.** The widget says so and asks for the manual mode |
| Sharing from the browser | Goes through the portal and PipeWire | Reads the screen directly, without the portal |
| KWin's native exclusion of windows | Only in screen and region recordings, not in still screenshots | Does not protect: programs read the screen without going through KWin |
| Manual mode, shortcut, generic notifications | Yes | Yes, by design; not tested |

### What was tested

Everything on Plasma 6.6.7 on Wayland, in an isolated session with a virtual screen and the simulated server. The videos were
checked frame by frame, in the area of the widget.

| Scenario | Noticed | Frames with data |
|---|---|---|
| Spectacle 6.6.6, screen recording | Yes | 0 of 127 |
| OBS 33.0.2, screen, starting straight into recording and without a dialog | Yes | 0 of 240 (8 s) |
| Chrome, entire screen (`getDisplayMedia`) | Yes, already in the picker | 0 of 12 |
| Firefox 162, entire screen, outside the snap confinement | Yes, already in the picker | 0 of 178 |
| Spectacle, still screenshot, mode off | **No** | **The data appear** |
| Spectacle, still screenshot, mode turned on by hand | Not applicable | Hidden |
| Task bar thumbnail | Ignored, as it should be | Not applicable |

**Not tested:** an X11 session; a real screen, with a graphics card and real monitors; real calls (Meet, Teams, Discord);
recording only a window or a region; Firefox inside the snap; KMS recorders; multiple screens.

## Local security

Other programs in the same user session can talk to the service over D-Bus, read what the widget shows and send messages. That
is the model of the Linux desktop, and it also applies to an unlocked KWallet. The login token is not exposed that way.

## What was verified, and where

| Verification | Where |
|---|---|
| Login, readings, chat, repeated sending and reconnection | Real Hermes with a fake model, on a local machine. Web app and `serve` surfaces |
| Monitoring and searching do not call the model | Counter of the fake model, on the same real Hermes |
| Search, and a KRunner question during another reply | Same real Hermes, web app and `serve` |
| File, image and context; connection loss right after sending; files at the size limit | Same real Hermes, web app and `serve` |
| Listing and changing the model, confirmation, connection loss midway, `config.yaml` intact and zero model calls | Same real Hermes, without internet access, web app and `serve` |
| Model picker: 186 models, search, keyboard, confirmation, refusal, no connection, privacy | Isolated Plasma 6.6.7, with the simulated server, light and dark |
| Attaching by button, dragging (window and panel icon) and Ctrl+V; progress, cancelling, privacy | Isolated Plasma 6.6.7, with the simulated server |
| Runner: loading without a restart, items, sending, search, notification, privacy and removal | Isolated KRunner and plasmashell 6.6.7, with the simulated server |
| Status without a login | Real remote server, read-only |
| Interface, settings dialog, panel and desktop | Isolated Plasma 6.6.7, with the simulated server, light and dark |
| Writing to and reading from KWallet | Real `kwalletd6`, with a throwaway wallet |
| Installing, activating, restarting after a crash, updating, removing | Real `systemd --user` and D-Bus, in a throwaway home folder |

Still to verify: listing and changing models with real providers, prices and the real cost notice (on the real Hermes the notice
exercised was the one about training on data; the cost one, only on the simulated server); attachments with the service under the
real systemd, dragging from Dolphin, pasting from Spectacle and from browsers, and with a real model; the runner in the
application launcher (Kickoff), which uses the same plugins, and with the real systemd; real Hindsight data; and the user's click
in the browser login, which is simulated in the tests.
