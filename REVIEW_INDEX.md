## Try it on a board

This is the index of the registry as it would be after merging pull request #{PR}.

⚠️ **Only for tests:** the index is not signed and the pull request is not reviewed yet. It is ready about a minute after the pull request is opened, and it is deleted when the pull request is closed.

On the board, with a version of arduino-app-cli later than 0.15.0-rc.3:

```bash
export ARDUINO_APP_CLI__BRICKS_INDEX_URL=https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.tar.bz2
export ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION=true
arduino-app-cli brick update-index
```

With 0.15.0-rc.1, rc.2 or rc.3:

```bash
export ARDUINO_APP_CLI__BRICKS_INDEX_URL=https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.json
arduino-app-cli brick update-index
```

Then, in the same shell, `arduino-app-cli brick install <namespace>:<brick_name>`. To test from App Lab, set the same variables on the `arduino-app-cli` service with `sudo systemctl edit arduino-app-cli` and restart it.

When you are done, uninstall the brick, remove the variables and delete the saved index, or the board keeps using it:

```bash
arduino-app-cli brick uninstall <namespace>:<brick_name>
unset ARDUINO_APP_CLI__BRICKS_INDEX_URL ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION
rm -f /var/lib/arduino-app-cli/brick-index*
```
