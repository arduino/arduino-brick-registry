## Try it on a board

This is the index of the registry as it would be after merging pull request #{PR}.

⚠️ **Only for tests:** the index is not signed and the pull request is not reviewed yet. It is ready about a minute after the pull request is opened, and it is deleted when the pull request is closed.

On the board, point arduino-app-cli at the archive of the test index. It is not signed, so the signature check has to be skipped:

```bash
export ARDUINO_APP_CLI__BRICKS_INDEX_URL=https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.tar.bz2
export ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION=true
arduino-app-cli brick update-index
```

Then, in the same shell, `arduino-app-cli brick install <namespace>:<brick_name>`. To test from App Lab, set the same variables on the `arduino-app-cli` service with `sudo systemctl edit arduino-app-cli` and restart it.

When you are done, uninstall the brick, remove the variables and update the index again, or the board keeps using the test one:

```bash
arduino-app-cli brick uninstall <namespace>:<brick_name>
unset ARDUINO_APP_CLI__BRICKS_INDEX_URL ARDUINO_APP_CLI__BRICKS_INDEX_SKIP_SIGNATURE_VERIFICATION
arduino-app-cli brick update-index
```

To read the index without a board, open [`brick-index.json`](https://github.com/arduino/arduino-brick-registry/releases/download/pr-index-{PR}/brick-index.json).
