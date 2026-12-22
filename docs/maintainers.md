# For maintainers

What you do as a reviewer of the brick registry, and what to do when something goes wrong. How authors publish is in the [guide for authors](../README.md).

## How a request flows

1. An author opens a submission or withdrawal issue from the [form](https://github.com/arduino/arduino-brick-registry/issues/new/choose).
2. The bot checks it. A rejected request gets a comment with the reason and the issue is closed.
3. Otherwise the bot opens a pull request with the manifest and posts the review checklist as its first comment. On a submission, the second comment tells how to try the brick on a board.
4. You review and merge. The issue closes and the index is published.

The bot acts once per issue: it ignores edits and closes a reopened issue again. A change of mind is a new issue.

## Reviewing a pull request

- **Start from the box at the top of the description.** It lists what needs your attention: a new namespace, containers and ports, Python packages, a release on an older line.
- **Follow the checklist** in the first comment.
- **Submissions only: try the brick on a board** with the [test index](#the-test-index-of-a-pull-request) of the pull request: the second comment has the commands.
- **Talk to the author on the issue.** The pull request conversation is locked.
- **Wait for the CLA check** (`license/cla`) to be green. If the bot warns that it could not link the commit to the submitter, verify the signature by hand.
- **To decline, close the issue.** Its pull request closes with it, and the other way round.

The bot has already checked:

| | |
| --- | --- |
| The release | A GitHub release asset of a public repository, within the size limits, with the declared SHA-256. Tag = `version`, repository = `brick_repo` |
| The zip | Release layout and nothing else, safe to extract, clean for the antimalware scan |
| The brick | `brick_config.yaml` fields, name rules, container images pinned by digest |
| The license | One OSI approved SPDX identifier, the same the repository declares at the release tag. A `LICENSE` file is not read |
| The author | `author_handle` = submitter, owner of the namespace, version not published yet |

The exact rules are in `.github/scripts/submit.py`.

## Namespaces

`bricks/<namespace>/OWNERS` lists the GitHub accounts that publish and withdraw in a namespace. An owner is recognised by the numeric id of the account, which never changes: a handle can be released and registered again by someone else.

- **First submission.** The bot creates `OWNERS` in the same pull request. Check that the claim is sensible: not someone else's name, not Arduino.
- **Later submissions.** Accepted only from the accounts of `OWNERS`, by id.
- **An owner changes handle.** The submission goes on, and the pull request tells you: update the handle in `OWNERS`. An account with the handle of an owner and another id is rejected.
- **Changes.** You edit `OWNERS` by hand, in an ordinary pull request: add a line, remove one, or replace the list to transfer the namespace. The bot never edits it.
- **Two claims at once.** The second pull request conflicts on `OWNERS`: decide who gets the namespace before merging.

One owner per line: account id, `+`, GitHub handle, then the name:

```
1234567+jdoe  Jane Doe
7654321+acme-bot  ACME Inc.
```

To read the id of an account:

```bash
gh api users/jdoe --jq .id
```

## When something goes wrong

| What you see | What to do |
| --- | --- |
| The bot says a tool could not run and leaves the issue open | Re-run the job from the Actions tab |
| The bot says it could not lock a pull request | Lock it by hand |
| A submission is rejected with "ask a maintainer" | The namespace folder has no `OWNERS`, or a line is not `<account_id>+<handle>`: fix it by hand |
| The `availability` issue lists a brick | Verify by hand, then ask the author or open a withdrawal. One night only is likely an outage |
| The nightly check stopped running | GitHub disables schedules after 60 days without activity: re-enable it from the Actions tab |
| A submission has no test index, or `main` changed since | Run Actions → Pull request index → Run workflow with the number of the pull request |
| A closed pull request still has its `pr-index-<number>` prerelease | The same: on a closed pull request the workflow deletes it |
| You edited a manifest or the index script by hand | Nothing is published until you run Actions → Index → Run workflow on `main` |

## The index

Every merge of a bot pull request rebuilds `brick-index.json`, the index of the registry, from the manifests. One invalid brick would make arduino-app-cli reject the whole index, so the job fails instead of publishing it.

### The test index of a pull request

Every open submission has its own index: the one of `main` with the pull request merged. It is published as the prerelease `pr-index-<number>`, not signed, only to try the brick before the merge. The prerelease and its tag are deleted when the pull request is closed, merged or not.

It is a snapshot: it does not follow `main`. Do not use it outside a test, since nobody has reviewed the brick yet.

## Files

| Path | Purpose |
| --- | --- |
| `bricks/<ns>/<brick>/manifest.yaml` | One per brick, written by the bot |
| `bricks/<ns>/OWNERS` | Owners of the namespace |
| `REVIEW_CHECKLIST.md`, `REVIEW_CHECKLIST_WITHDRAWAL.md` | The checklists the bot posts |
| `REVIEW_INDEX.md` | How to try a submission on a board: a comment of the bot and the notes of the prerelease, `{PR}` is the number |
| `templates/release.yml` | Release workflow authors copy into their repository |
| `.github/workflows/`, `.github/scripts/` | The bot: submit, withdraw, issue lifecycle, linked issue, CLA, availability, index |
