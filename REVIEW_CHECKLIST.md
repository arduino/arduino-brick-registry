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
- [ ] **First submission only:** you installed and ran the brick on a board.
