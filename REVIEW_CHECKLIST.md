## Review checklist

The bot has checked the release, the zip and the format of the metadata. What is left needs a person.

### Identity
- [ ] `id`, `name` and `author` do not imitate Arduino, another author or a well-known Python package (`numpy`, `requests`…).
- [ ] **New namespace only:** the claim is sensible.
- [ ] The CLA check is green and the bot posted no CLA warning.

### Code
- [ ] It does only what the description says: no unexpected network calls, subprocesses, telemetry or writes outside its folder.
- [ ] No credentials, hard-coded paths or board-specific hacks: what can change is a declared variable.
- [ ] It is written like an Arduino brick: public class exported from `__init__.py`, `@brick` decorator, clean start and stop.
- [ ] Dependencies are in the App Bricks base image, or the README says what the brick installs.
- [ ] **Containers only:** every image comes from a publisher you can trust or inspect, and the services expose only the ports, mounts and devices the brick needs.

### Docs
- [ ] The README has the sections of an Arduino brick README and agrees with the code.
- [ ] The examples, and `docs/API.md` when present, use the API as it is.

### Release
- [ ] No warning in the Antimalware row of the description.
- [ ] **New version only:** the version bump matches the change (patch, minor, major).
- [ ] **First submission only:** you installed and ran the brick on a board, see below.

### Try it on a board
This pull request has its own index, [`brick-index.json`](https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.json): the registry as it would be after the merge. It is ready about a minute after the pull request is opened and is deleted when it is closed. It is only for tests, so it is not signed and the signature check has to be skipped:

```bash
export ARDUINO_APP_CLI__BRICKS_INDEX_URL=https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.tar.bz2
export ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION=true
arduino-app-cli brick update-index
arduino-app-cli brick install <namespace>:<brick_name>
```

To test from App Lab, set the same variables on the service with `sudo systemctl edit arduino-app-cli` and restart it.

When you are done, uninstall the brick, remove the variables and update the index again, or the board keeps using the test one:

```bash
arduino-app-cli brick uninstall <namespace>:<brick_name>
unset ARDUINO_APP_CLI__BRICKS_INDEX_URL ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION
arduino-app-cli brick update-index
```
