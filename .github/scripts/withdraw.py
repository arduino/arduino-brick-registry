# SPDX-FileCopyrightText: Copyright (C) Arduino s.r.l. and/or its affiliated companies
#
# SPDX-License-Identifier: MPL-2.0

"""Checks of a brick withdrawal issue and update of the brick manifest.

Reads the issue form body, finds bricks/<namespace>/<brick_name>/manifest.yaml,
verifies that the submitter is an owner of the namespace (bricks/<namespace>/OWNERS,
where an owner is a GitHub account recognised by its numeric id) and removes the requested version from
the `versions` list, or the whole brick folder when no version is given or the
last one is withdrawn. OWNERS is never touched: a namespace left without bricks
stays reserved to its owners.

Outcomes go through GITHUB_OUTPUT (ok, reason, branch, brick_dir, pr_title,
summary). The script never exits non-zero on a withdrawal error: the workflow decides.
"""

from __future__ import annotations

import argparse
import keyword
from dataclasses import dataclass
import shutil
import sys
from pathlib import Path

import yaml

from submit import (
    NAME_RE,
    NS_RE,
    OWNERS_FILE,
    OMITTED,
    SubmissionError,
    load_manifest,
    md_cell,
    md_code,
    md_table,
    parse_form,
    find_owner,
    renamed_from,
    semver_key,
    set_outputs,
)

FORM_ID = "Brick id"
FORM_VERSION = "Version to withdraw"
FORM_REASON = "Reason"


def field(fields: dict[str, str], label: str) -> str:
    value = fields.get(label, "").strip()
    return "" if value == "_No response_" else value


def check_form(fields: dict[str, str]) -> tuple[str, str, str | None]:
    """Return (namespace, brick_name, version or None for the whole brick)."""
    brick_id = field(fields, FORM_ID)
    if not brick_id:
        raise SubmissionError(f"the form field `{FORM_ID}` is empty")
    if brick_id.count(":") != 1:
        raise SubmissionError(f"`{brick_id}` must have the form `<namespace>:<brick_name>`")
    ns, name = brick_id.split(":")
    if not NS_RE.match(ns) or not NAME_RE.match(name) or keyword.iskeyword(ns) or keyword.iskeyword(name):
        raise SubmissionError(f"`{brick_id}` is not a valid brick id")
    version = field(fields, FORM_VERSION) or None
    if version is not None:
        version = version.lstrip("vV")
        semver_key(version)
    return ns, name, version


@dataclass
class Withdrawal:
    brick_dir: Path
    removed: list[str]  # versions withdrawn
    kept: list[str]  # versions left in the brick registry
    whole: bool  # the brick folder is removed
    owner: str  # why the submitter may withdraw, for the pull request


def withdraw(root: Path, ns: str, name: str, version: str | None, submitter: str, submitter_id: int) -> Withdrawal:
    """Apply the withdrawal under root."""
    brick_dir = root / "bricks" / ns / name
    manifest_path = brick_dir / "manifest.yaml"
    manifest = load_manifest(manifest_path)
    if manifest is None:
        raise SubmissionError(f"`{ns}:{name}` is not in the brick registry")
    versions = list(manifest.get("versions") or [])
    published = [str(v["version"]) for v in versions]
    if version is None:
        removed = published
    else:
        if version not in published:
            raise SubmissionError(
                f"version `{version}` of `{ns}:{name}` is not published; published: " + ", ".join(published)
            )
        removed = [version]

    # any owner of the namespace may withdraw any version of its bricks
    owners_path = root / "bricks" / ns / OWNERS_FILE
    if not owners_path.is_file():
        raise SubmissionError(f"namespace `{ns}` has bricks but no `bricks/{ns}/{OWNERS_FILE}` file; ask a maintainer")
    try:
        _, owner = find_owner(ns, owners_path, submitter, submitter_id)
    except SubmissionError as e:
        raise SubmissionError(f"{e}: only an owner can withdraw `{ns}:{name}`")
    owner_status = f"owner of the namespace (listed in `bricks/{ns}/{OWNERS_FILE}`)"
    previous_handle = renamed_from(owner, submitter)
    if previous_handle:
        owner_status += (
            f". ⚠️ The owner changed handle: `{OWNERS_FILE}` records the account as @{previous_handle} "
            f"(same account id). Update the handle in `{OWNERS_FILE}`"
        )
    kept = [v for v in versions if str(v["version"]) not in removed]

    kept_versions = [str(v["version"]) for v in kept]
    if not kept:
        shutil.rmtree(brick_dir)
        return Withdrawal(brick_dir, removed, kept_versions, True, owner_status)
    manifest["versions"] = kept
    header = "# Written by the registry bot from the submitted zip. Do not edit by hand.\n"
    manifest_path.write_text(
        header + yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True, width=120),
        encoding="utf-8",
    )
    return Withdrawal(brick_dir, removed, kept_versions, False, owner_status)


def render_pr_summary(ns: str, name: str, w: Withdrawal, reason: str, submitter: str, issue: int) -> str:
    """The pull request body above the footer: header line and the Withdrawal table (the checklist is a comment)."""
    what = "the whole brick" if w.whole else ", ".join(w.removed)
    lines = [f"Requested by @{submitter} · issue #{issue} · {md_code(f'{ns}:{name}')} withdrawal of {what}", ""]
    lines += ["### Withdrawal", ""] + md_table(["", ""], [
        ["Brick", md_cell(md_code(f"{ns}:{name}"))],
        ["Versions removed", md_cell(", ".join(w.removed))],
        ["Whole brick", "yes: the brick leaves the brick registry" if w.whole
         else md_cell("no: still published " + ", ".join(w.kept))],
        ["Reason", md_cell(reason or OMITTED)],
        ["Requested by", md_cell(f"@{submitter}, {w.owner}")],
    ])
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--body-file", required=True)
    ap.add_argument("--submitter", required=True)
    ap.add_argument(
        "--submitter-id", required=True, type=int,
        help="numeric id of the submitter's GitHub account, from the issue event: it identifies the owner of a namespace",
    )
    ap.add_argument("--issue", required=True, type=int)
    ap.add_argument("--repo-root", default=".")
    args = ap.parse_args()

    root = Path(args.repo_root).resolve()
    fields = parse_form(Path(args.body_file).read_text(encoding="utf-8"))
    try:
        ns, name, version = check_form(fields)
        w = withdraw(root, ns, name, version, args.submitter, args.submitter_id)
    except SubmissionError as e:
        set_outputs({"ok": "false", "reason": str(e)})
        print(f"withdrawal rejected: {e}")
        return 0

    what = "all versions" if w.whole else version
    set_outputs(
        {
            "ok": "true",
            "branch": f"withdrawal/{args.issue}-{ns}-{name}" + (f"-{version}" if version else ""),
            "brick_dir": str(w.brick_dir.relative_to(root)),
            "pr_title": f"Withdraw {ns}:{name} {what}",
            "summary": render_pr_summary(ns, name, w, field(fields, FORM_REASON), args.submitter, args.issue),
        }
    )
    print(f"withdrawal prepared: {ns}:{name} {what}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
