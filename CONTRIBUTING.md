# Contributing

## Develop and test

```bash
./scripts/test.sh
```

The tests use the simulated server and an isolated D-Bus: they do not touch your wallet, session or network. GitHub runs the
same script at every push and pull request. There, a skipped suite counts as a failure.

To use the widget with the simulated server, start it and set the address to `http://127.0.0.1:9119`. User and password are
`demo`:

```bash
python3 mock/mock_hermes.py
```

Messages with "approve", "ask" or "fail" simulate those situations. Server failures can also be provoked:

```bash
curl -X POST localhost:9119/__mock -H 'Content-Type: application/json' -d '{"down": true}'
```

Options: `down`, `gateway_down`, `no_ws`, `drop_ws`, `expire`, `cron_finish` (`"ok"` or `"error"`) and, for attachments,
`slow_upload`, `cut_upload` (drops in the middle of the next sending) and `no_files` (without the file route).

`tests/test_contract.py` compares the client with a real Hermes. It **creates conversations and calls the model**, so use a test
instance. The variables are described in the file.

Rules that the tests check:

- Only `HermesClient.qml` talks to the service, and no page talks to Hermes.
- Every text that comes from the server declares `textFormat` in QML.
- Monitoring, searching and listing never call the model.
- With privacy mode on, hidden data do not leave the service.

## Translate

Texts are written in English in the code, inside `i18n()`/`i18np()` in QML and `_()` in Python. The translations are in `po/`, one
file per language, in the usual gettext format.

To start a language, for example Spanish, and later to collect new texts:

```bash
./scripts/translations.py update es
```

Fill in the `msgstr` lines of `po/es.po`, check with `./scripts/translations.py check` and install with `./scripts/install.sh`.
Two files outside `po/` also have translated lines: `plasmoid/metadata.json` (description of the widget) and
`packaging/io.github.jarodsim.hermescompanion.krunner.desktop`. In `runner.py`, `SEARCH` has the word for "sessions" in each language.

## Publish a version

1. Describe the changes in `CHANGELOG.md`, under a heading such as `## 0.6.0 (unreleased)`.
2. Prepare the version. This sets the number in the service and in the widget, and the date in the changelog:

   ```bash
   ./scripts/release.sh 0.6.0
   ```

3. Commit and push to `main`.

If the tests pass, GitHub creates the tag `v0.6.0` and a release with the packages, their checksums and the changelog notes. As
long as the latest heading says "(unreleased)", or if the version already exists, nothing is published.

The KDE Store has to be updated by hand, with the `.plasmoid` file of the release. The store installs only the widget: its page
must say that the helper service is installed from the `.tar.gz`, with `./scripts/install.sh`.
