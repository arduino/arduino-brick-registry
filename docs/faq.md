# Frequently asked questions

For authors who share their bricks. To start, read the [README](../README.md).

- [Submission](#submission)
  - [What happens after I create the issue?](#what-happens-after-i-create-the-issue)
  - [Why was my submission rejected?](#why-was-my-submission-rejected)
  - [Can I change my submission after creating the issue?](#can-i-change-my-submission-after-creating-the-issue)
  - [How do I cancel a submission?](#how-do-i-cancel-a-submission)
  - [Where do I talk with the reviewers?](#where-do-i-talk-with-the-reviewers)
  - [Do I sign the CLA every time?](#do-i-sign-the-cla-every-time)
  - [My brick was flagged as malware, but it is not](#my-brick-was-flagged-as-malware-but-it-is-not)
- [Repository and releases](#repository-and-releases)
  - [Can the brick repository be private?](#can-the-brick-repository-be-private)
  - [Can I publish the same version again?](#can-i-publish-the-same-version-again)
  - [Can I publish a fix for an older version?](#can-i-publish-a-fix-for-an-older-version)
  - [Can I delete a release or my repository after the brick is published?](#can-i-delete-a-release-or-my-repository-after-the-brick-is-published)
- [Namespaces](#namespaces)
  - [Who can publish in my namespace?](#who-can-publish-in-my-namespace)
  - [Is the namespace freed when I withdraw all my bricks?](#is-the-namespace-freed-when-i-withdraw-all-my-bricks)
- [Security and malware reporting](#security-and-malware-reporting)

## Submission

### What happens after I create the issue?

The bot answers in the issue at once, and within a couple of minutes it gives the result of its checks:

- **Rejected**: the comment gives the reason and the issue is closed.
- **Accepted**: the brick is ready for review. The first time, the comment asks you to sign the Arduino CLA and links the page to do it.

An Arduino maintainer then reviews the brick. When it is approved, the issue closes and the version is in the brick registry.

### Why was my submission rejected?

The reason is in the bot's comment. The most common ones:

- The release tag is not the `version` of `brick_config.yaml`: the tag is `1.2.0`, not `v1.2.0`.
- The release is not in the repository of `brick_repo`, or the repository is private.
- The zip has files outside the [layout](brick-repository.md#layout): build it with the release workflow.
- The brick is not in `src/<namespace>/<brick_name>/`, or the two folders are not the two parts of the `id`.
- The version is already in the brick registry.
- The namespace belongs to someone else.

Fix the cause, publish a new release and submit it with a new issue.

### Can I change my submission after creating the issue?

No. The bot reads the issue once, when you create it: later edits have no effect, and a reopened issue is closed again. Close the issue and open a new one.

### How do I cancel a submission?

Close the issue, at any time before the brick is approved.

### Where do I talk with the reviewers?

In the issue. Comments, questions and answers go there.

### Do I sign the CLA every time?

No. You sign the Arduino Contributor License Agreement once with your GitHub account, also if you signed it for another Arduino repository. You are asked again only when Arduino publishes a new version of the agreement.

### My brick was flagged as malware, but it is not

Every zip is scanned with [ClamAV](https://www.clamav.net/). Report the false positive to ClamAV with its [form](https://www.clamav.net/reports/fp) and say so in a comment on the issue: a maintainer will follow up.

## Repository and releases

### Can the brick repository be private?

No. The repository and its releases must be public: App Lab downloads the brick from the release.

### Can I publish the same version again?

No. Every version is published once. To change anything, increase `version` and publish a new release.

### Can I publish a fix for an older version?

Yes. Versions need not be published in order: `1.4.1` after `2.0.0` is a normal submission.

### Can I delete a release or my repository after the brick is published?

Keep them: the brick registry points to your release, so a deleted release or repository makes that version unavailable. Unavailable versions are reported to the maintainers, who may withdraw them. To remove a version, [withdraw it](../README.md#withdraw-a-brick).

## Namespaces

### Who can publish in my namespace?

The owners of the namespace: you, after your first brick. Any owner can publish new bricks and new versions in it, and withdraw them. To add an owner, open an issue for the maintainers.

An owner is your GitHub account, not your handle: if you change handle you keep the namespace.

### Is the namespace freed when I withdraw all my bricks?

No. The namespace stays yours.

## Security and malware reporting

If you think you found a vulnerability, malware or other security-related defect in a brick of the brick registry, please take a look at our [security policy](https://www.arduino.cc/en/security) and report it to our Security Team 🛡️.

Thank you!

E-mail contact: security@arduino.cc
