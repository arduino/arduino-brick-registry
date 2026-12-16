# Arduino Brick Registry

A community-contributed collection of Bricks: reusable building blocks for Arduino projects in Arduino App Lab.

## About the registry

The Arduino Brick Registry (the "Registry") is a public index of Bricks created and maintained by members of the Arduino community. It gives makers, educators and developers one place to discover, share and reuse building blocks contributed by others.

The Registry is a catalog of third-party contributions. Each Brick is written, owned and maintained by its author on GitHub. Arduino curates the catalog, but Arduino does not develop, endorse or support the Bricks contained in the catalog.

## What is a Brick?

A Brick is a self-contained, reusable module for Arduino App Lab that packages a specific capability (for example, a sensor integration, a cloud connector, an AI model or a UI component) so it can be dropped into an Arduino application without rewriting it from scratch.

The Registry only references Bricks: Arduino does not host or keep a cached copy of their code. Each Brick is published by its author as a zip package and hosted on the author's own GitHub account. When you install a Brick, Arduino App Lab downloads it directly from GitHub and checks that it is exactly the package Arduino reviewed. The Brick's "repository" link in Arduino App Lab takes you to the author's source repository on GitHub, where you can find its documentation, license and support channel.

## Share your Brick

Did you build a [custom Brick](https://docs.arduino.cc/software/app-lab/bricks/custom-bricks/) in Arduino App Lab? Share it here, and everyone can add it to their apps. Your Brick stays in your own GitHub repository: the Registry lists it.

1. **Put the Brick in a public GitHub repository.** The Brick folder of your app goes in `src/<namespace>/<brick_name>/`, the two parts of its `id`: apps import it as `<namespace>.<brick_name>`. See [Prepare the brick repository](docs/brick-repository.md).
2. **Add a few fields to `brick_config.yaml`.** They are listed [below](#fields-to-add).
3. **Publish a release.** Copy [`templates/release.yml`](templates/release.yml) to `.github/workflows/release.yml` of your repository, then publish a GitHub release with the version as its tag. The workflow packages the Brick and adds a submission link to the release notes.
4. **Submit.** Open that link: the [submission form](../../issues/new?template=submit-brick.yml) is already filled in. Tick the box and create the issue.
5. **Automated Checks.** A bot downloads the package from GitHub and runs automated checks.
6. **Arduino reviews the submission.** An Arduino engineer performs a limited review of the submission (see [Limited checks only](#limited-checks-only)).
7. **Your Brick is listed.** Once approved, the Registry records a reference to your package and its checksum, and your Brick becomes discoverable in Arduino App Lab. No copy of the code is stored by Arduino. You follow everything in your issue, which is also the place to ask questions.

All Brick submissions require your acceptance of the Arduino Contributor License Agreement ("CLA"). The first time you submit a Brick, the link to sign the CLA arrives in your issue and it takes one click to accept.

### Submission checklist

Before submitting a Brick to Arduino, you must confirm you satisfy ALL of the following requirements:

- The Brick is completely open source, under a license approved by the Open Source Initiative (OSI) and declared in the `license` field of `brick_config.yaml`;
- You have the right to distribute the Brick;
- A README explains what the Brick does, how to use it, and its requirements;
- The Brick ID uses a namespace that is yours: a new one, or one you already publish in;
- The author field names the people or organization behind the Brick (i.e., you), not Arduino;
- The code contains no malware, obfuscated code, hidden data collection, or hard-coded credentials (such as passwords, API keys or tokens);
- The Brick does not infringe trademarks, copyrights or other rights of third parties;
- The zip will remain available, unchanged, at the same address on GitHub for as long as it is listed. If the zip's address on GitHub is removed or modified, the Brick can no longer be installed.

## Fields to add

A custom Brick already has `id`, `name` and its `variables`. To share it, `brick_config.yaml` needs these:

```yaml
id: acme:soil_sensor
version: 1.0.0
name: Soil Sensor
description: Reads soil moisture and reports when the plant needs water.
author: Jane Doe
author_handle: jdoe
brick_repo: https://github.com/jdoe/soil-sensor-brick
license: MIT
```

| Field | What to write |
| --- | --- |
| `id` | `<namespace>:<brick_name>`. The namespace is a name you choose: your login, your organization, a product |
| `version` | The version you are publishing, like `1.0.0`. It is also the tag of the release |
| `description` | One sentence on what the Brick does |
| `author` | Your name, or your organization |
| `author_handle` | Your GitHub login |
| `brick_repo` | The address of your repository |
| `license` | The [open source license](docs/brick-repository.md#license) of the Brick, like `MIT` |

The first Brick you publish in a namespace makes it yours: after that, only you publish there.

The [repository guide](docs/brick-repository.md#brick_configyaml) has the optional fields: category, supported boards and more.

## Publish a new version

Published versions of Bricks placed on the Registry never change. To publish a new version of your Brick, change `version`, publish a new release and open the link in its notes. It goes through the same checks and review process described above.

## Withdraw a Brick

Open [Withdraw a brick version](../../issues/new?template=withdraw-brick.yml) and say which version to remove, or leave it empty to remove the whole Brick. Do not delete or replace a published zip while it is still listed on the Registry.

Arduino may, at its sole discretion, refuse, suspend or remove any Brick at any time, for example in case of security concerns, license problems, abandoned maintenance, or a breach of the [Arduino Terms of Service](https://www.arduino.cc/en/terms-conditions/) or CLA.

## More

- [Frequently asked questions](docs/faq.md): rejections, changes after submitting, the CLA, namespaces;
- [Prepare the brick repository](docs/brick-repository.md): layout, `brick_config.yaml`, examples, containers, releases;
- [For maintainers](docs/maintainers.md): how the registry works and how to review.

## Disclaimer

### Third-party code

All Bricks in the Registry are contributed by third parties, not Arduino. They are not developed, owned or maintained by Arduino. Inclusion of a Brick in the Registry does not constitute an endorsement, certification or recommendation by Arduino. Each Brick is governed by its own open-source license and its author is responsible for its development, content, maintenance and support. Nothing in this Disclaimer modifies, supersedes or limits any rights or obligations under the applicable open-source license.

### No hosting, no cached copy

Arduino does not host, mirror or keep a cached copy of any Brick. The Registry only stores a reference to the author's package hosted on GitHub and its checksum, and Arduino App Lab downloads the Brick directly from the author's host on GitHub. Arduino has no control over, and cannot guarantee, the availability of third-party hosts on GitHub. If a package is removed or modified after review, Arduino App Lab will refuse to install it and the Brick will no longer be installable.

### Limited checks only

Before listing a Brick on the Registry, Arduino performs certain limited automated and manual checks, as described below.

These checks are limited in scope and do not constitute a comprehensive code review, security audit, safety assessment, functional test, or certification. Approval for listing in the Registry does not constitute any representation or warranty by Arduino regarding a Brick's functionality, reliability, security, safety, compliance with applicable laws, or freedom from vulnerabilities, malicious code, or third-party intellectual property claims.

The checks consist of:

- automated checks on the zip package's structure and metadata, including its declared license, and a malware scan of its content;
- a review checklist completed by an Arduino engineer, covering the identity of the Brick, the behavior of its code, its documentation and its release;
- for first submissions of Bricks, performing a basic trial run on an Arduino board.

### No warranty and limitation of liability

Bricks are provided "AS IS" and "AS AVAILABLE", without warranty of any kind, express or implied, including but not limited to warranties of merchantability, fitness for a particular purpose, accuracy, reliability, security, compatibility and non-infringement. To the maximum extent permitted by applicable law, Arduino shall not be liable for any direct, indirect, incidental, special or consequential damages (including damage to hardware, loss of data, or personal injury) arising from or relating to the downloading, importing, installation, execution, the use of, or inability to use, any Brick listed in the Registry.

### End user responsibility

You, as the end user, are solely responsible for evaluating, testing and deciding whether a Brick is appropriate for your intended use, and for complying with its applicable license terms and with applicable laws. You should review the Brick's documentation, source code and associated risks before use, particularly in applications involving safety, security, personal data or interaction with physical hardware.

### Contributor responsibility

By submitting a Brick, you confirm that you have all the rights needed to distribute it under the stated license, and that it does not violate any law or third-party right. You remain responsible for your code and its maintenance.

"Arduino" and the Arduino logo are trademarks of Arduino S.r.l. Listing a Brick does not grant any right to use Arduino trademarks.

## Support & reporting problems

Support for a Brick is provided only by its author/maintainer. For bugs, questions, feature requests or any other issue related to a third-party Brick, contact the author/maintainer only through the communication channel indicated in the Brick's source repository (reachable from the "repository" link in Arduino App Lab). Please do not open issues about a Brick's functionality in this repository or through Arduino support channels: Arduino does not maintain third-party Bricks and will close such requests.

Issues in this repository are only for submitting and withdrawing Bricks, through the two available forms. If you believe a Brick infringes your rights, report it to dsa@arduino.cc, as described on the [Arduino Digital Services Act](https://www.arduino.cc/en/digital-services-act/) page, and we will evaluate whether to remove it from the Registry.

### Security and malware reporting

If you think you found a vulnerability, malware or other security-related defect in a Brick of the Registry, please take a look at our [security policy](https://www.arduino.cc/en/security) and report it to our Security Team: security@arduino.cc.
