# SPDX-FileCopyrightText: Copyright (C) Arduino s.r.l. and/or its affiliated companies
#
# SPDX-License-Identifier: MPL-2.0

"""Check that the bricks of the registry can still be downloaded.

Reads every bricks/<namespace>/<brick_name>/manifest.yaml and asks GitHub,
without credentials, as arduino-app-cli does on a board:

- the repository of the brick (`brick_repo`): it must answer, so it exists and
  is public;
- the zip of every version (`url`): it must answer, be as long as the `size`
  the manifest records and, once downloaded, have its `sha256`. A zip that
  was replaced after the review is found this way.

Every check has one of three outcomes:

- available;
- unavailable: the server says the resource is not there (404, 410) or the
  zip is not the one that was published (size or hash differ). This is what
  a deleted or private repository, a deleted release or a replaced asset
  look like;
- not verified: no answer, a timeout, a server error or a rate limit, after
  the retries. It says nothing about the brick: an outage of GitHub or of the
  network of the runner looks like this.

Before the bricks, a repository known to be public is asked (--canary): when
it does not answer, GitHub cannot be reached from here and the run reports
nothing.

The report is a Markdown file for the issue the workflow keeps for the
maintainers, with two tables: what is not available and what could not be
verified. It ends with a state comment: the day each entry was first seen
and for how many runs in a row. A run reads the state of the previous report
(--previous) to carry it on: an entry seen one night only is likely an
outage, one that stays is to look into. An entry that was not available and
cannot be verified tonight moves to the second table and says what it was.

Usage: check_availability.py [--bricks-dir bricks] [--previous body.md]
                             [--report report.md]
Outputs for GitHub Actions: reachable (true/false), unavailable and
unverified (counts), new (the entries not in the previous report, or that
became unavailable since, one per line).
Exits 0 whatever it finds; 1 only when a manifest cannot be read.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml

MANIFEST_FILE = "manifest.yaml"
USER_AGENT = "app-bricks-registry-bot"
TIMEOUT_S = 30
# waits before the second and the third attempt of a check that gave no verdict
RETRY_WAITS_S = (3, 10)
CANARY_URL = "https://github.com/arduino/arduino-app-cli"
STATE_RE = re.compile(r"<!-- availability-state: (\{.*\}) -->")

AVAILABLE, UNAVAILABLE, UNCHECKED = "available", "unavailable", "not verified"


@dataclass
class Outcome:
    status: str
    detail: str = ""


def fetch(url: str, expected_size: int | None = None, expected_sha: str | None = None) -> Outcome:
    """One request without credentials. The body is read only when there is a hash to compare."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            length = resp.headers.get("Content-Length")
            if expected_size is not None and length and int(length) != expected_size:
                return Outcome(UNAVAILABLE, f"the zip is {length} bytes, the manifest records {expected_size}")
            if expected_sha is not None:
                digest = hashlib.sha256()
                while chunk := resp.read(1 << 20):
                    digest.update(chunk)
                if digest.hexdigest() != expected_sha:
                    return Outcome(UNAVAILABLE, "the SHA-256 of the zip is not the one the manifest records")
            return Outcome(AVAILABLE)
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return Outcome(UNAVAILABLE, f"HTTP {e.code}")
        return Outcome(UNCHECKED, f"HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        return Outcome(UNCHECKED, str(getattr(e, "reason", e)) or type(e).__name__)


def check(url: str, expected_size: int | None = None, expected_sha: str | None = None, fetch_fn=fetch) -> Outcome:
    """`fetch`, tried again when it gives no verdict."""
    outcome = fetch_fn(url, expected_size, expected_sha)
    for wait in RETRY_WAITS_S:
        if outcome.status != UNCHECKED:
            break
        time.sleep(wait)
        outcome = fetch_fn(url, expected_size, expected_sha)
    return outcome


@dataclass
class Item:
    """One thing checked: the repository of a brick, or one of its versions."""

    key: str  # `<id>` for the repository, `<id>@<version>` for a version
    brick: str
    version: str  # empty for the repository
    url: str
    handles: list[str]
    issue: int | None  # the submission issue of the version
    outcome: Outcome


def load_manifests(bricks_dir: Path) -> list[dict]:
    manifests = []
    for path in sorted(bricks_dir.glob(f"*/*/{MANIFEST_FILE}")):
        manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"{path} is not a YAML mapping")
        manifests.append(manifest)
    return manifests


def check_bricks(manifests: list[dict], check_fn=check) -> list[Item]:
    items = []
    repos: dict[str, Outcome] = {}  # a repository can hold more than one brick: asked once
    for manifest in manifests:
        brick = str(manifest.get("id") or "")
        versions = [v for v in manifest.get("versions") or [] if isinstance(v, dict)]
        handles = sorted({str(v["author_handle"]) for v in versions if v.get("author_handle")}, key=str.lower)
        repo = str(manifest.get("brick_repo") or "").strip()
        if repo:
            if repo not in repos:
                repos[repo] = check_fn(repo)
            items.append(Item(brick, brick, "", repo, handles, None, repos[repo]))
        for v in versions:
            version = str(v.get("version") or "")
            size = v.get("size") if isinstance(v.get("size"), int) else None
            sha = str(v.get("sha256") or "") or None
            handle = [str(v["author_handle"])] if v.get("author_handle") else handles
            issue = v.get("submission_id") if isinstance(v.get("submission_id"), int) else None
            items.append(Item(f"{brick}@{version}", brick, version, str(v.get("url") or ""), handle, issue,
                              check_fn(str(v.get("url") or ""), size, sha)))
    return items


def read_state(previous: Path | None) -> dict[str, dict]:
    """The entries of the previous report: key -> {status, since, runs, detail, was?}."""
    if previous is None or not previous.is_file():
        return {}
    m = STATE_RE.search(previous.read_text(encoding="utf-8"))
    try:
        state = json.loads(m.group(1)) if m else {}
    except json.JSONDecodeError:
        return {}
    return {k: v for k, v in state.items() if isinstance(v, dict)} if isinstance(state, dict) else {}


def next_state(items: list[Item], previous: dict[str, dict], today: str) -> dict[str, dict]:
    """What is not available or not verified, with the day it was first seen and the runs in a row.

    An entry that was unavailable and cannot be verified today keeps, in `was`, what it was.
    """
    state = {}
    for item in items:
        if item.outcome.status == AVAILABLE:
            continue
        before = previous.get(item.key)
        entry = {
            "status": item.outcome.status,
            "since": before["since"] if before else today,
            "runs": (before.get("runs", 1) + 1) if before else 1,
            "detail": item.outcome.detail,
        }
        if item.outcome.status == UNCHECKED and before:
            was = before["detail"] if before.get("status") == UNAVAILABLE else before.get("was")
            if was:
                entry["was"] = was
        state[item.key] = entry
    return state


def md_handles(handles: list[str]) -> str:
    """Links to the profiles, without `@`: the report must not notify the authors."""
    return ", ".join(f"[{h}](https://github.com/{h})" for h in handles) or "unknown"


def table(rows: list[tuple[Item, dict]]) -> list[str]:
    lines = [
        "| Brick | Version | What | Since | Runs | Author | Submission | Checked |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item, entry in sorted(rows, key=lambda r: (r[0].brick, r[0].version)):
        what = f"{'zip' if item.version else 'repository'}: {entry['detail']}"
        if entry.get("was"):
            what += f" (before: {entry['was']})"
        lines.append(
            f"| `{item.brick}` | {item.version or 'all'} | {what} | {entry['since']} | {entry['runs']} | "
            f"{md_handles(item.handles)} | {f'#{item.issue}' if item.issue else ''} | [link]({item.url}) |"
        )
    return lines


def report(items: list[Item], state: dict[str, dict], today: str) -> str:
    rows = [(i, state[i.key]) for i in items if i.key in state]
    unavailable = [r for r in rows if r[1]["status"] == UNAVAILABLE]
    unverified = [r for r in rows if r[1]["status"] == UNCHECKED]
    lines = [
        f"Bricks of the registry checked without credentials, as boards download them: state of {today}. "
        "Since is the first day the entry was seen, Runs the checks in a row it has been in this report.",
        "",
        "Verify by hand before acting: open the link, look at the repository and its releases, ask the author. "
        "The withdrawal of a version is its author's request or a maintainer pull request, never automatic.",
        "",
        f"### Not available ({len(unavailable)})",
        "",
        "GitHub answered that the repository or the zip is not there (404, 410), or the zip is not the one "
        "that was published (size or SHA-256 differ). A repository made private or deleted, a deleted release "
        "and a replaced asset look like this.",
        "",
    ]
    lines += table(unavailable) if unavailable else []
    lines += [
        "",
        f"### Not verified ({len(unverified)})",
        "",
        "No verdict after three attempts: no answer, a timeout, a server error or a rate limit. It says nothing "
        "about the brick: an outage looks like this. Look into the ones that stay for several runs.",
        "",
    ]
    lines += table(unverified) if unverified else []
    lines += ["", f"<!-- availability-state: {json.dumps(state, sort_keys=True)} -->", ""]
    return "\n".join(lines)


def write_outputs(**values: str) -> None:
    target = os.environ.get("GITHUB_OUTPUT")
    text = ""
    for key, value in values.items():
        mark = f"EOF_{uuid.uuid4().hex}"
        text += f"{key}<<{mark}\n{value}\n{mark}\n"
    if target:
        with open(target, "a", encoding="utf-8") as out:
            out.write(text)
    else:
        print(text, end="")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--bricks-dir", type=Path, default=Path("bricks"))
    ap.add_argument("--previous", type=Path, help="body of the previous report, to carry its state on")
    ap.add_argument("--report", type=Path, default=Path("availability.md"))
    ap.add_argument("--canary", default=CANARY_URL, help="public URL asked first, to tell an outage")
    args = ap.parse_args()

    try:
        manifests = load_manifests(args.bricks_dir)
    except (ValueError, yaml.YAMLError, UnicodeDecodeError) as e:
        print(f"::error::{e}")
        return 1

    canary = check(args.canary)
    if canary.status != AVAILABLE:
        print(f"::warning::{args.canary} did not answer ({canary.detail}): GitHub cannot be reached, nothing checked")
        write_outputs(reachable="false", unavailable="0", unverified="0", new="")
        return 0

    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    previous = read_state(args.previous)
    items = check_bricks(manifests)
    state = next_state(items, previous, today)
    args.report.write_text(report(items, state, today), encoding="utf-8")

    by_key = {i.key: i for i in items}
    new = [
        f"- `{k}`, {state[k]['status']}: {state[k]['detail']} · author {md_handles(by_key[k].handles)}"
        for k in sorted(state)
        if k not in previous or (state[k]["status"] == UNAVAILABLE and previous[k].get("status") != UNAVAILABLE)
    ]
    unavailable = sum(e["status"] == UNAVAILABLE for e in state.values())
    unverified = len(state) - unavailable
    for item in items:
        print(f"{item.outcome.status:12} {item.key}  {item.outcome.detail}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### Availability\n\n{len(items)} check(s): {unavailable} not available, {unverified} not verified.\n\n")
            if state:
                f.write(args.report.read_text(encoding="utf-8"))
    write_outputs(reachable="true", unavailable=str(unavailable), unverified=str(unverified), new="\n".join(new))
    return 0


if __name__ == "__main__":
    sys.exit(main())
