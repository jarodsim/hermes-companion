# Hermes API used by the widget

Everything below was read in the source code of commit `4f198968` and exercised against a real local instance of that
commit, on both surfaces (`hermes serve` and the web app of the Gateway). This is not official documentation of Hermes.

## The two APIs

| | API server of the Gateway | Administrative API (dashboard/web app) |
|---|---|---|
| Implementation | `gateway/platforms/api_server.py` | `hermes_cli/web_routers/` |
| Default port | 8642 | 9119 (dashboard) or 9120 (web app) |
| Activation | `API_SERVER_ENABLED=true` | `hermes dashboard` or `webapp.enabled` |
| Authentication | `Authorization: Bearer <API_SERVER_KEY>` (single key) | session per user, with renewal |
| Format | OpenAI compatible, `/v1/runs`, SSE | management REST and JSON-RPC over WebSocket |
| Use in the widget | not used | **used** |

## Endpoints used

| Method and route | Purpose | Login |
|---|---|---|
| `GET /api/status` | availability, Gateway, platforms, memory and disk | optional (reduced without a login) |
| `GET /auth/native/authorize` | start of the login, in the browser | no |
| `POST /auth/native/token` | exchanges code + PKCE for tokens | no |
| `POST /auth/native/refresh` | renews tokens | no |
| `POST /auth/native/logout` | revokes the login (web app only) | no |
| `GET /api/sessions?order=recent` | recent sessions, with ETag | yes |
| `GET /api/sessions/search?q=…&limit=N` | session search | yes |
| `GET /api/sessions/{id}/messages` | conversation and task results | yes |
| `GET /api/cron/jobs` and `/{id}/runs` | scheduled jobs and runs | yes |
| `GET /api/analytics/usage?days=N` | tokens and costs | yes |
| `GET /api/memory` | active memory provider (Hindsight) | yes |
| `GET /api/model/auxiliary` | server default model (field `main`) | yes |
| `GET /api/model/options?explicit_only=1` | available models, only when the picker opens | yes |
| `POST /api/chat/image-upload` | receives an image for the next message | yes |
| `POST /api/chat/file-upload` | receives a file (web app only) | yes |
| `POST /api/auth/ws-ticket` | single-use ticket (30 s) for the WebSocket | yes |
| `WS /api/ws` | events and chat | ticket |

### Search

`q` and `limit` (1 to 100) are the only parameters used. The route also accepts `profile`, `source`, `sources` and
`exclude_sources`. It queries the SQLite database of Hermes, without calling the model.

- It searches, in this order, by session id, message text (each word counts as the beginning of a word) and title.
- Compacted sessions count as one: `session_id` is the most recent part, the one that can be continued.
- `snippet` comes with `>>>` and `<<<` around what was found. The service removes the marks.
- Without `role`, the match was in the id or in the title, and `snippet` is the preview or a notice: the service uses
  `preview`. With `role: "tool"`, the passage is tool output, and is not shown.
- The searched text goes in the address of the request, and Hermes logs searches that take more than 1 second.

### Attachments

The file is transferred first, and the message only refers to it.

| | Image | Other file |
|---|---|---|
| Route | `POST /api/chat/image-upload` | `POST /api/chat/file-upload`; on `hermes serve`, 404 |
| Body | JSON: `data_url` (base64) and `filename` | `multipart/form-data`, field `file` |
| Limit | 25 MiB, once decoded | 16 MiB (413 above that) |
| Response used | `path` | `staged_upload` |
| Link to the message | `prompt.submit` with `attachments: [{path, mime}]` | `file.attach` returns `ref_text`, which goes in the text |
| Kept on the server for | 24 hours | 7 days; the copy in `attachments/`, no limit found |

- `attachments` accepts up to 10 items, with only the keys `path` and `mime`, only PNG, JPEG, GIF or WebP and only paths
  returned by the image route. An empty list is refused with `invalid_params`: without images, the field is left out.
- `file.attach` takes `session_id`, `name` and `staged_upload`, or `data_url` in place of the latter. The second form
  exists on both surfaces, and is the one used when the file route does not exist.
- `ref_text` is `@file:<path on the server>`, between backticks if there are spaces. Hermes replaces the reference with
  the content of the file, if it is text, or with a note with the path.
- **Any `@file:`, `@url:` or `@diff` in the text is expanded.** In copied text, the service replaces the `@` with `＠`, as
  Hermes does with third-party text, so that a copied page cannot order a file of the server to be opened.
- An image without text is accepted, but Hermes puts a question of its own in its place. The widget sends "See the
  attachment.".
- In the history, the message comes back with the references, `--- Attached Context ---` and `--- Context Warnings ---`
  blocks and, for images, `@image:…`, `[Image attached at: …]` or `[screenshot]` lines. The service reduces everything to
  the name of the attachment.
- `image.attach`, `pdf.attach`, `media.attach`, `clipboard.paste` and `input.detect_drop` read files or the clipboard **of
  the server**: they are of no use to a remote client.

### Model

| To | What works | What not to use |
|---|---|---|
| Read the one of the conversation | `info.model` and `info.provider` of `session.create` and `session.resume`; event `session.info` | |
| Read the default | `main` of `GET /api/model/auxiliary`: only reads the settings | `/api/model/info`, which queries the provider |
| List | `GET /api/model/options?explicit_only=1` | `refresh=1`, which queries all providers |
| Change in the conversation | `session.mutate` with `operation: "model"` | `config.set`: refused on the current surface and, on the old one, could write `config.yaml` |
| Change the default | (outside the widget) `POST /api/model/set` | |

`model.save_key` and `model.disconnect` deal with credentials and are not used.

**Listing.** Without `refresh`, the route answers with the catalogues that Hermes already has on disk. Even so it may query
the address of the self-hosted server in use and, in the background, expired prices and catalogues. These are network
queries to providers, not model calls, which is why the list is only requested when the user opens it. The response also
brings `api_url`, `key_env`, `auth_type` and account consumption, which the service discards. `pricing` holds texts per
million tokens; empty means unknown.

**Changing.** Parameters, all mandatory and no other accepted: `session_id`, `request_id`, `expected_revision`,
`expected_generation`, `operation` and `payload` (`model`, `provider` and, when confirming, `confirm`).

- **Scope: that session only.** It is stored in it, holds when resuming it and does not alter `config.yaml`, other
  sessions, channels or scheduled jobs. It does not produce a turn. `revision` and `execution_generation` come from a
  `session.resume` made right before.
- Response: `model`, `provider`, `revision` and `execution_generation`. Whoever follows the session receives
  `session.info` and `session.updated`.
- Repeating the `request_id` returns the same receipt, without changing again. With an outdated revision, the error is
  `revision_conflict`.
- **During a reply** the reply is not interrupted: `status: "deferred"` comes back, and the change is applied when the turn
  ends. The widget does not get to ask: it explains that one must wait.
- **Confirmation**: `status: "confirmation_required"`, `confirm_message` and `confirm`, without changing anything. It
  happens above US$ 20 per million input tokens or US$ 100 per million output tokens, with models that train on the data
  and in large conversations. The `confirm` is only valid for the same model and the same revision.
- **A model that does not exist may be accepted**, if the provider exists. The service only asks for what came in the list.
- `payload: {"model": "reset"}` went back to the default model but kept the previous provider. The widget does not use it.
- `provider: "custom"` may be resolved to another self-hosted server that has a name. The service compares the receipt with
  the request.
- Errors mention provider addresses: the service removes them from the text.

`POST /api/model/set` with `scope: "main"` writes `config.yaml`. It applies to new sessions of all channels and also to the
ones that follow the settings, such as those of Telegram and of scheduled jobs.

## WebSocket

Subprotocols: `hermes-gateway-v1` and `hermes-gateway-ticket.<ticket>` (the ticket does not go in the URL).
Messages are JSON-RPC 2.0.

**Methods:** `client.capabilities`, `session.create`, `session.resume`, `session.list` (`scope: live`),
`session.events.since`, `prompt.submit`, `file.attach`, `session.mutate`, `session.interrupt`, `session.detach`,
`approval.respond`, `clarify.respond`.

**Events:** `sessions.changed`, `cron.changed`, `platforms.changed`, `message.start`, `message.delta`,
`message.complete`, `tool.start`, `tool.complete`, `approval.request`, `approval.settled`, `approval.cancelled`,
`clarify.request`, `clarify.settled`, `session.info`, `session.updated`, `error`.

Confirmed behaviors worth recording:

- `approval.respond`, `clarify.respond` and `session.interrupt` require `execution_generation`.
- `session.create` with a `title` that already exists returns the existing session; the widget sends no title.
- In a deleted conversation, `session.resume`, `prompt.submit` and `session.mutate` answer `not_found` (code 4001), on both
  surfaces. The widget only takes the conversation as lost when `session.resume` says so; restarting the server does not
  delete it.
- A repeated `submission_id` with different text or attachments is refused with `admission_conflict`.
- While starting, the web app answers `{"error":"gateway_not_ready"}`.
- A session created with `source: "tui"` is stored with origin `local`.
- Sending `prompt.submit` again with the same `submission_id` returns the same `admission_id`, without a new turn. A filled
  `outcome` means that the turn has already ended.
- `message.start` brings `user_submission_id`, which identifies one's own sending, `user_text` (absent above 65,536
  characters) and `user_attachment_refs`.
- The first turns of a conversation cost one extra call: Hermes generates the title of the session.
- One connection follows several sessions at the same time, and each event brings the `session_id`.
- The login redirects to the public address configured in Hermes, when there is one.
