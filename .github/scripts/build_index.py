# SPDX-FileCopyrightText: Copyright (C) Arduino s.r.l. and/or its affiliated companies
#
# SPDX-License-Identifier: MPL-2.0

"""Build brick-index.json, the index arduino-app-cli downloads, from the manifests.

Reads every bricks/<namespace>/<brick_name>/manifest.yaml and writes one JSON
file in the shape the CLI parses (arduino/arduino-app-cli#797):

    {"bricks": [{"id", "namespace", "author", "name", "description", "license"?,
                 "brick_repo"?,
                 "releases": [{"version", "url", "hash", "size", "readme_url"?,
                               "supported_boards"?}]}]}

From a manifest to the index:
- id, name, author: as they are; namespace: the part of the id before `:`.
- description: at the brick level, the one of the newest version (the manifest
  records it on every version), cut to DESCRIPTION_MAX_CHARS with a final
  "..." included in the limit, so long descriptions do not weigh on the index.
- license: at the brick level, the one of the newest version, as the
  description.
- brick_repo: as it is, the repository of the brick.
- versions -> releases: version, url and size as they are; sha256 -> hash;
  supported_boards only when the version declares it: a release without it
  is for every board.
- readme_url: the documentation of that version, src/<namespace>/<brick_name>/README.md
  in the repository of the release at the tag of the release. It is built
  from the url of the zip, not stored in the manifest: the repository and the
  tag are the ones the zip was published under, and the path is the layout
  the bot requires. arduino-app-cli ignores the fields it does not know.
- Not carried over: category, and min_app_cli,
  author_handle, submission_id, submit_timestamp of each version.
- No `deprecated` field: there is no deprecation flow yet.

The index is checked with the rules the CLI applies when it loads it: one
invalid brick makes the CLI reject the whole index, so the script fails
instead of writing it. It fails also when a manifest lacks what the bot
always records: description, license, brick_repo, a GitHub release as url. Bricks are sorted by id, releases by version, oldest
first, as in the index arduino-app-cli tests with.

Usage: build_index.py [--bricks-dir bricks] [--out brick-index.json]
Exits 1, listing every problem found, when the index would be invalid. In a
GitHub Actions job it also writes a summary of the index to the job page.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
from pathlib import Path

import yaml

from submit import BOARDS, GH_RELEASE_RE, SubmissionError, semver_key

INDEX_FILE = "brick-index.json"
MANIFEST_FILE = "manifest.yaml"
DESCRIPTION_MAX_CHARS = 256
ELLIPSIS = "..."
# arduino-app-cli: both parts of the id become folder and Python module names.
CLI_ID_PART_RE = re.compile(r"^[a-z][a-z0-9_]*$")
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")
HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def truncate(text: str, limit: int = DESCRIPTION_MAX_CHARS) -> str:
    """`text` cut to `limit` characters, the final ELLIPSIS included, or as it is when it fits."""
    if len(text) <= limit:
        return text
    return text[: limit - len(ELLIPSIS)].rstrip() + ELLIPSIS


def readme_url(brick_id: str, url: object) -> str | None:
    """The README of the brick at the tag of the release `url` is an asset of; None when it cannot be told."""
    m = GH_RELEASE_RE.match(str(url or ""))
    namespace, _, name = brick_id.partition(":")
    if not m or not CLI_ID_PART_RE.match(namespace) or not CLI_ID_PART_RE.match(name):
        return None
    owner, repo, tag, _ = m.groups()
    return f"https://github.com/{owner}/{repo}/blob/{tag}/src/{namespace}/{name}/README.md"


def release_entry(brick_id: str, version: dict) -> dict:
    entry = {
        "version": str(version.get("version", "")),
        "url": version.get("url"),
        "hash": version.get("sha256"),
        "size": version.get("size"),
    }
    entry["readme_url"] = readme_url(brick_id, version.get("url"))
    boards = version.get("supported_boards")
    if boards:
        entry["supported_boards"] = list(boards)
    return entry


def sorted_releases(releases: list[dict]) -> list[dict]:
    """The releases by version, oldest first; as they are when a version is invalid (reported later)."""
    try:
        return sorted(releases, key=lambda r: semver_key(r["version"]))
    except SubmissionError:
        return releases


def by_version(manifest: dict) -> list[dict]:
    """The version entries, oldest first; as they are when a version is invalid (reported by brick_problems)."""
    versions = [v for v in manifest.get("versions") or [] if isinstance(v, dict)]
    try:
        return sorted(versions, key=lambda v: semver_key(str(v.get("version", ""))))
    except SubmissionError:
        return versions


def newest_description(manifest: dict) -> str:
    """The description of the newest version."""
    versions = by_version(manifest)
    return str(versions[-1].get("description") or "") if versions else ""


def newest_license(manifest: dict) -> str:
    """The license of the newest version."""
    versions = by_version(manifest)
    return str(versions[-1].get("license") or "").strip() if versions else ""


def brick_entry(manifest: dict) -> dict:
    brick_id = str(manifest.get("id") or "")
    entry = {
        "id": brick_id,
        "namespace": brick_id.split(":", 1)[0],
        "author": str(manifest.get("author") or "").strip(),
        "name": str(manifest.get("name") or "").strip(),
        "description": truncate(" ".join(newest_description(manifest).split())),
    }
    entry["license"] = newest_license(manifest)
    entry["brick_repo"] = str(manifest.get("brick_repo") or "").strip()
    entry["releases"] = sorted_releases([release_entry(brick_id, v) for v in manifest.get("versions") or []])
    return entry


def release_problems(brick_id: str, r: dict) -> list[str]:
    ref = f"{brick_id}@{r['version']}"
    problems = []
    if not SEMVER_RE.match(r["version"]):
        problems.append(f"{brick_id}: invalid version `{r['version']}`")
    url = urllib.parse.urlparse(str(r["url"] or ""))
    if url.scheme not in ("https", "http") or not url.netloc:
        problems.append(f"{ref}: invalid url `{r['url']}`")
    if not isinstance(r["hash"], str) or not HASH_RE.match(r["hash"]):
        problems.append(f"{ref}: invalid SHA-256 `{r['hash']}`")
    if not isinstance(r["size"], int) or isinstance(r["size"], bool) or r["size"] <= 0:
        problems.append(f"{ref}: invalid size `{r['size']}`")
    if not r["readme_url"]:
        problems.append(f"{ref}: the url is not an asset of a GitHub release")
    boards = r.get("supported_boards", [])
    if not all(b in BOARDS for b in boards):
        problems.append(f"{ref}: `supported_boards` must be a list of " + ", ".join(f"`{b}`" for b in BOARDS))
    return problems


def brick_problems(brick: dict, ns_dir: str, name_dir: str) -> list[str]:
    """What would make the CLI reject this brick (and so the whole index)."""
    brick_id = brick["id"]
    problems = []
    parts = brick_id.split(":")
    if len(parts) != 2 or not all(CLI_ID_PART_RE.match(p) for p in parts):
        problems.append(f"invalid brick id `{brick_id}`: expected `<namespace>:<name>`, each [a-z][a-z0-9_]*")
    elif parts != [ns_dir, name_dir]:
        problems.append(f"brick id `{brick_id}` does not match its folder `bricks/{ns_dir}/{name_dir}/`")
    if not brick["name"]:
        problems.append(f"{brick_id}: missing name")
    if not brick["author"]:
        problems.append(f"{brick_id}: missing author")
    if not brick["description"]:
        problems.append(f"{brick_id}: the newest version has no description")
    if not brick["license"]:
        problems.append(f"{brick_id}: the newest version has no license")
    repo = urllib.parse.urlparse(brick["brick_repo"])
    if repo.scheme != "https" or not repo.netloc:
        problems.append(f"{brick_id}: invalid brick_repo `{brick['brick_repo']}`")
    if not brick["releases"]:
        problems.append(f"{brick_id}: no releases")
    seen = set()
    for r in brick["releases"]:
        problems += release_problems(brick_id, r)
        m = SEMVER_RE.match(r["version"])
        key = m.groups() if m else r["version"]
        if key in seen:
            problems.append(f"{brick_id}: duplicate release {r['version']}")
        seen.add(key)
    return problems


def build_index(bricks_dir: Path) -> tuple[dict, list[str]]:
    """The index of every manifest under bricks_dir, and the problems found (empty when valid)."""
    bricks, problems, seen = [], [], set()
    for path in sorted(bricks_dir.glob(f"*/*/{MANIFEST_FILE}")):
        where = path.relative_to(bricks_dir.parent).as_posix()
        try:
            manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (yaml.YAMLError, UnicodeDecodeError) as e:
            problems.append(f"`{where}` cannot be parsed: {e}")
            continue
        if not isinstance(manifest, dict):
            problems.append(f"`{where}` is not a YAML mapping")
            continue
        brick = brick_entry(manifest)
        problems += [f"`{where}`: {p}" for p in brick_problems(brick, path.parent.parent.name, path.parent.name)]
        if brick["id"] in seen:
            problems.append(f"`{where}`: duplicate brick `{brick['id']}`")
        seen.add(brick["id"])
        bricks.append(brick)
    bricks.sort(key=lambda b: b["id"])
    return {"bricks": bricks}, problems


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--bricks-dir", type=Path, default=Path("bricks"))
    ap.add_argument("--out", type=Path, default=Path(INDEX_FILE))
    args = ap.parse_args()

    index, problems = build_index(args.bricks_dir)
    if problems:
        for p in problems:
            print(f"::error::{p}")
        print(f"{len(problems)} problem(s): {args.out} not written", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    releases = sum(len(b["releases"]) for b in index["bricks"])
    print(f"{args.out}: {len(index['bricks'])} brick(s), {releases} release(s)")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"### {args.out.name}\n\n{len(index['bricks'])} brick(s), {releases} release(s)")
            f.write(f" from commit `{os.environ.get('GITHUB_SHA', 'unknown')}`.\n\n")
            f.writelines(f"- `{b['id']}`: " + ", ".join(r["version"] for r in b["releases"]) + "\n" for b in index["bricks"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
