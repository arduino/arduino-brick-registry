# Prepare the brick repository

One public GitHub repository per brick.

## Layout

```
<your repository>/
  .github/workflows/release.yml
  src/
    <namespace>/
      <brick_name>/
        __init__.py
        brick_config.yaml
        README.md
        requirements.txt
        brick_compose.yaml
  examples/
    <example>/
      app.yaml
      python/main.py
  docs/
    API.md
  LICENSE
```

| Path | |
| --- | --- |
| `src/<namespace>/` | Required. It holds the brick folder and nothing else, not even an `__init__.py` |
| `src/<namespace>/<brick_name>/` | Required. The brick folder of your App Lab app, as it is |
| `src/<namespace>/<brick_name>/README.md` | Required. The documentation of the brick, shown in the brick registry |
| `requirements.txt`, `brick_compose.yaml` | Optional. Python packages and [containers](#containers) |
| `examples/` | Optional. [Example apps](#examples) |
| `docs/API.md` | Optional. Reference of classes and methods |
| `LICENSE` | Optional. The text of your [license](#license) |
| `.github/workflows/release.yml` | Recommended. See [Publish a release](#publish-a-release) |

Your repository can hold anything else, such as tests or tools. Only the paths above are published, so whatever the brick needs when it runs must be inside `src/<namespace>/<brick_name>/`.

## Namespace and brick name

The two folders of `src/<namespace>/<brick_name>/` are the two parts of the `id`, and the name apps import. The brick `acme:soil_sensor` is in `src/acme/soil_sensor/`:

```python
from acme.soil_sensor import SoilSensor
```

- Both names: lowercase letters, digits and `_`, starting with a letter. `acme_labs`, not `acme-labs`.
- The namespace: not the name of a Python standard library module (`json`, `time`, ...) and not `arduino`.
- Inside the brick, import your own modules with relative imports: `from .driver import Driver`.

## brick_config.yaml

```yaml
id: acme:soil_sensor
version: 1.0.0
name: Soil Sensor
description: Reads soil moisture and reports when the plant needs water.
author: Jane Doe
author_handle: jdoe
brick_repo: https://github.com/jdoe/soil-sensor-brick
license: MIT

category: miscellaneous
min_app_cli: 0.15.0
supported_boards: [unoq, ventunoq]
variables:
  - name: SOIL_THRESHOLD
    description: Moisture below which the plant needs water
    default_value: "30"
```

Required:

| Field | |
| --- | --- |
| `id` | `<namespace>:<brick_name>` |
| `version` | Semantic version, published once. Equal to the release tag: `1.2.0`, not `v1.2.0` |
| `name`, `description` | Shown in the brick registry |
| `author` | Your name or organization |
| `author_handle` | Your GitHub login. You are the one who submits |
| `brick_repo` | `https://github.com/<owner>/<repo>`, the repository the release is published from |
| `license` | SPDX identifier of an open source license. See [License](#license) |

Optional:

| Field | |
| --- | --- |
| `category` | `ai`, `audio`, `image`, `video`, `text`, `location`, `storage`, `ui` or `miscellaneous` |
| `min_app_cli` | Oldest arduino-app-cli version you tested with |
| `supported_boards` | `unoq`, `ventunoq`. Every board when absent |
| `variables` | Settings of the brick: `name`, `description` and, unless required, `default_value` |
| `ports` | Ports the brick serves on |
| `requires_display` | `webview`, to show the page the brick serves |
| `requires_services` | Arduino services started with the app, like `arduino:genie_audio` |
| `required_devices` | `camera`, `microphone`, `speaker` |
| `mount_devices_into_container` | `true` gives your containers access to the devices |

## License

A brick is open source: its license is one approved by the [Open Source Initiative](https://opensource.org/licenses), so everyone can read, use and change it.

`license` is one identifier of the [SPDX license list](https://spdx.org/licenses/) with "OSI Approved" there, such as `MIT`, `Apache-2.0` or `MPL-2.0`. The brick registry lists the brick under the license you declare, and checks that the `brick_config.yaml` of your repository at the release tag declares the same.

Not accepted: several licenses at once (`MIT OR Apache-2.0`), custom licenses and licenses OSI has not approved, such as the Creative Commons ones (`CC0-1.0` included).

A `LICENSE` file with the text of the license is optional and the registry does not read it: that it agrees with `license` is up to you. Many licenses ask for their text to go with the code.

## Namespaces

The first brick published in a namespace makes it yours. To publish in a namespace someone else owns, ask the owner or open an issue for the maintainers.

## Documentation

`src/<namespace>/<brick_name>/README.md` follows the structure of the Arduino bricks: Overview, Features, Prerequisites, Code example and usage, Configuration, Methods, Errors, License.

## Examples

Every folder in `examples/` is an App Lab app that uses your brick. See the [Arduino App specification](https://github.com/arduino/arduino-app-cli/blob/main/docs/app-specification.md) for how to write one.

- `app.yaml` and `python/main.py` are required.
- A `sketch/` folder needs both `sketch.ino` and `sketch.yaml`.
- Leave out `.cache/` and `data/`.

## Containers

A brick that needs containers declares them in `src/<namespace>/<brick_name>/brick_compose.yaml`. Every image is pinned by digest:

```yaml
services:
  my-runner:
    image: ghcr.io/acme/my-runner:1.2.0@sha256:<64 hex>
```

- No `build:` section and no variables in `image`.
- A board variant goes in `brick_compose.<board>.yaml`, for example `brick_compose.unoq.yaml`.

To read the digest of an image you published:

```bash
docker buildx imagetools inspect ghcr.io/acme/my-runner:1.2.0
```

## Publish a release

**Use the release workflow**: it assembles everything for you.

1. Copy [`templates/release.yml`](../templates/release.yml) to `.github/workflows/release.yml` of your repository, once.
2. Set `version` in `brick_config.yaml` and commit.
3. Publish a GitHub release whose tag is that version.

Within a minute the release has the zip of your brick and, in its notes, the link **Click here to submit this release to Arduino Brick Registry**. If something is wrong, the notes say so and link the details: fix it and publish a new release.

<details>
<summary>Without the workflow</summary>

Build the zip from the tag, attach it to a GitHub release and note its SHA-256:

```bash
git archive --format=zip -o <brick_name>-<version>.zip <version> -- src examples docs/API.md LICENSE
sha256sum <brick_name>-<version>.zip
gh release create <version> <brick_name>-<version>.zip
```

Leave out the optional paths your repository does not have. Then open [Submit a brick version](../../../issues/new?template=submit-brick.yml) and paste the address of the zip and the hash.

</details>

## Limits

- The zip is at most 50 MB, 200 MB once extracted, 100 MB per file.
- No symlinks, executable files or `__pycache__` folders.
- The repository is public, and every zip is scanned for malware.
