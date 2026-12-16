# SPDX-FileCopyrightText: Copyright (C) Arduino s.r.l. and/or its affiliated companies
#
# SPDX-License-Identifier: MPL-2.0

"""Formal checks of a brick submission issue and generation of its manifest.

Reads the issue form body, downloads the zip within limits, verifies the
SHA-256 given in the form, inspects the archive without executing anything,
scans the zip and its extracted tree with ClamAV (the official image through
Docker, or a local clamscan), reads brick_config.yaml and
the optional brick_compose.yaml and its board variants brick_compose.<board>.yaml (every service image pinned by digest), checks that the submitter may publish in the
namespace (bricks/<namespace>/OWNERS, created when the namespace is free: an owner
is a GitHub account, recognised by its numeric id) and
writes bricks/<namespace>/<brick_name>/manifest.yaml (one manifest per brick;
a new version is added to its `versions` list).

The zip holds this layout and nothing else of the brick repository, at its
root or inside one top-level folder:

    src/<namespace>/<brick_name>/
                          the Python module: __init__.py, brick_config.yaml and
                          README.md (the brick documentation) required;
                          requirements.txt, brick_compose.yaml and other
                          modules optional
    examples/<example>/   optional App Lab apps: app.yaml and python/main.py
    docs/API.md           optional: the API the brick provides
    LICENSE               optional: the text of the license `brick_config.yaml`
                          declares (the bot does not read it)

Namespace and brick name are imposed: the folders of src/<namespace>/<brick_name>/
are the two parts of the id, and apps import the brick as <namespace>.<brick_name>.
src/<namespace>/ holds the brick folder and nothing else: a file there, an
__init__.py above all, would hide the other bricks of the namespace on the board.

The release workflow authors copy from templates/release.yml mirrors the
checks of inspect_zip, read_config, check_license and read_compose: keep the
two in sync.

Every outcome is reported through GITHUB_OUTPUT (ok, reason, id, version,
manifest, files, branch, pr_title, summary) so the workflow can
comment and open the PR; `files` lists, space separated, every path the bot
wrote (the manifest, and OWNERS when the namespace is claimed).
The script never exits non-zero on a submission error: the workflow decides.
It exits 1 on a failure of the bot or its tools (BotError, e.g. the ClamAV image
cannot be pulled or clamscan cannot run), after setting `bot_error`: the issue stays open and the job is re-run.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import datetime as dt
import hashlib
import json
import keyword
import os
import re
import subprocess
import sys
import time
import tempfile
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

import yaml

MAX_ZIP_BYTES = 50 * 1024 * 1024  # proposal value, to be confirmed
# Size of the content once extracted, from the sizes the zip declares (extraction
# never writes more than those). Kept below the ClamAV limits (CLAMSCAN_LIMITS),
# which skips larger files unscanned: whatever is accepted has been scanned.
MAX_EXTRACTED_BYTES = 200 * 1024 * 1024  # proposal value, to be confirmed
MAX_EXTRACTED_FILE_BYTES = 100 * 1024 * 1024  # proposal value, to be confirmed
DOWNLOAD_TIMEOUT_S = 60  # proposal value, to be confirmed

# brick_config.yaml fields the manifest is built from (top level and version
# entry). Any other key is shown to the reviewer in the pull request and never
# reaches the manifest.
CORE_FIELDS = (
    "id",
    "version",
    "name",
    "description",
    "category",
    "author",
    "author_handle",
    "brick_repo",
    "min_app_cli",
    "license",
)
REQUIRED_FIELDS = ("id", "version", "name", "description", "author", "author_handle", "brick_repo", "license")
# Optional compatibility fields of brick_config.yaml: their shape is checked.
# The pull request shows supported_boards (Compatibility section) and points
# out requires_services and requires_display (attention box) and ports (with
# the containers). Only the ones in MANIFEST_VERSION_FIELDS are copied into
# the version entry of the manifest.
COMPATIBILITY_FIELDS = (
    "supported_boards",
    "requires_display",
    "ports",
    "requires_services",
    "model",
    "model_by_boards",
    "ai_frameworks_compatibility",
)
MANIFEST_VERSION_FIELDS = ("supported_boards",)
# Files the brick module folder (src/<namespace>/<brick_name>/) must contain.
REQUIRED_BRICK_FILES = ("__init__.py", "brick_config.yaml", "README.md")
# Optional text of the license, at the root of the repository tree: the bot does not read it.
LICENSE_FILE = "LICENSE"
# The SPDX license list: every identifier, with the flag of the OSI approved ones.
SPDX_LICENSES_URL = "https://raw.githubusercontent.com/spdx/license-list-data/main/json/licenses.json"
LICENSE_DOCS = "see `docs/brick-repository.md#license` in the registry"
# Optional documentation of the API the brick provides.
# The name is case-sensitive: arduino-app-cli reads exactly this path on the board.
API_DOCS_FILE = "docs/API.md"
# Files every example folder (examples/<name>/) must contain: the App Lab app layout.
REQUIRED_EXAMPLE_FILES = ("app.yaml", "python/main.py")
# The Arduino App specification (docs/app-specification.md of arduino-app-cli):
# name of the app folder, files of the optional sketch folder, and the folders
# an app keeps at runtime, which a published example must not ship.
EXAMPLE_NAME_RE = re.compile(r"^[A-Za-z0-9_ -]+$")
REQUIRED_SKETCH_FILES = ("sketch.ino", "sketch.yaml")
RESERVED_EXAMPLE_DIRS = (".cache", "data")


def example_problem(example: str, files: list[str]) -> str | None:
    """Why `examples/<example>/` is not a valid App Lab app, or None when it is."""
    base = f"examples/{example}/"
    if not EXAMPLE_NAME_RE.match(example):
        return (
            f"the example folder `examples/{example}/` has an invalid name: an app folder may contain only "
            "letters, digits, underscores, dashes and spaces"
        )
    for required in REQUIRED_EXAMPLE_FILES:
        if base + required not in files:
            return f"`{base}` is not an App Lab app: `{required}` is missing"
    if any(f.startswith(base + "sketch/") for f in files):
        for required in REQUIRED_SKETCH_FILES:
            if f"{base}sketch/{required}" not in files:
                return f"`{base}sketch/` is not a valid sketch folder: `{required}` is missing"
    for reserved in RESERVED_EXAMPLE_DIRS:
        if any(f.startswith(f"{base}{reserved}/") for f in files):
            return (
                f"`{base}{reserved}/` must not be published: `{reserved}` is a folder the app fills at runtime, "
                "remove it from the repository"
            )
    return None
FORM_URL = "Zip URL"
FORM_SHA = "SHA-256 of the zip"
FORM_NOTES = "Notes for the reviewer (optional)"
# Namespace and brick name become folder and Python module names on the board
# (arduino-app-cli installs a brick in <namespace>/<name>/): lowercase Python
# identifiers starting with a letter, and not Python keywords.
NS_RE = re.compile(r"^[a-z][a-z0-9_]*$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
IDENTIFIER_RULE = "a lowercase Python identifier (letters, digits and `_`, starting with a letter, not a Python keyword)"


def identifier_problem(what: str, value: str) -> str | None:
    """Why `value` cannot be a namespace or brick name, or None when it can."""
    if keyword.iskeyword(value):
        return f"{what} `{value}` is a Python keyword: it must be {IDENTIFIER_RULE}"
    if NAME_RE.match(value):
        return None
    hint = value.replace("-", "_")
    suggestion = f"; for example `{hint}`" if hint != value and NAME_RE.match(hint) and not keyword.iskeyword(hint) else ""
    return f"{what} `{value}` must be {IDENTIFIER_RULE}{suggestion}"


# An app imports a brick as `from <namespace>.<brick_name> import ...`, so the
# namespace must not be the name of a module the app already has. The standard library is the
# one of the interpreter running this check: submit.yml and the release workflow
# pin it to the Python of the App Bricks base image, where the apps run.
STDLIB_MODULES = sys.stdlib_module_names
# `arduino` is the package of the Arduino App framework.
RESERVED_NAMESPACES = ("arduino",)


def reserved_name_problem(what: str, value: str) -> str | None:
    """Why `value` cannot be a namespace although it is an identifier, or None when it can."""
    if value in STDLIB_MODULES:
        owner = "a module of the Python standard library"
    elif value in RESERVED_NAMESPACES:
        owner = "the package of the Arduino App framework"
    else:
        return None
    return (
        f"{what} `{value}` is the name of {owner}: an app imports a brick as `<namespace>.<brick_name>`, "
        "so the two would clash; choose another namespace"
    )


SEMVER_RE = re.compile(
    r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)
# GitHub login: alphanumerics and single hyphens, 39 characters at most.
HANDLE_RE = re.compile(r"^[A-Za-z0-9](?:-?[A-Za-z0-9]){0,38}$")
GH_RELEASE_RE = re.compile(
    r"^https://github\.com/([^/]+)/([^/]+)/releases/download/([^/]+)/([^/]+)$"
)
# brick_compose.yaml: every service image pinned by digest. Image reference
# grammar of the distribution spec: optional registry host (with port), path
# components in lowercase, optional tag, digest.
COMPOSE_SERVICE_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
IMAGE_REPO_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)*(?::[0-9]+)?/)?"
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*$"
)
IMAGE_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
IMAGE_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class SubmissionError(Exception):
    """A problem the author has to fix; reported as an issue comment."""


class BotError(Exception):
    """A failure of the bot or of its tools, not of the submission: the job fails and the issue stays open."""


class NotFound(BotError):
    """The URL answered 404."""


# ---------------------------------------------------------------- form ----


def parse_form(body: str) -> dict[str, str]:
    """Split a GitHub Issue Forms body into {label: value}."""
    fields: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in body.splitlines():
        if line.startswith("### "):
            if current is not None:
                fields[current] = "\n".join(lines).strip()
            current = line[4:].strip()
            lines = []
        elif current is not None:
            lines.append(line)
    if current is not None:
        fields[current] = "\n".join(lines).strip()
    return fields


def check_form(fields: dict[str, str]) -> tuple[str, str]:
    """Return (url, sha256). Both are mandatory: the hash pins the bytes the reviewer looked at."""
    url = fields.get(FORM_URL, "").strip()
    sha = normalize_sha(fields.get(FORM_SHA, ""))
    if not url or url == "_No response_":
        raise SubmissionError(f"the form field `{FORM_URL}` is empty")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise SubmissionError(f"the zip URL must be HTTPS: `{url}`")
    if is_on_the_fly_archive(url):
        raise SubmissionError(
            "archives GitHub generates on the fly (`/archive/...`) are not accepted, because their bytes are not "
            "guaranteed to stay identical: attach the zip to a release and submit the asset URL"
        )
    if not GH_RELEASE_RE.match(url):
        raise SubmissionError(
            f"the zip must be an asset of a GitHub release, `https://github.com/<owner>/<repo>/releases/download/"
            f"<tag>/<file>.zip`: `{url}` is not. The registry links the documentation of each version from the "
            "repository and the tag of its release"
        )
    if not sha or sha == "_no response_":
        raise SubmissionError(f"the form field `{FORM_SHA}` is empty")
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise SubmissionError("the SHA-256 must be 64 hexadecimal characters (an optional `sha256:` prefix is accepted)")
    return url, sha


def normalize_sha(raw: str) -> str:
    """Lowercase hex of the hash as typed: `sha256:` prefix (with or without spaces after the colon)
    and a trailing file name, as `sha256sum` prints it, are tolerated."""
    value = raw.strip()
    if value.lower().startswith("sha256:"):
        value = value[len("sha256:"):].strip()
    return value.split()[0].lower() if value else ""


def is_on_the_fly_archive(url: str) -> bool:
    """GitHub archives of a tag or branch are generated on request and not guaranteed byte-stable."""
    return "/archive/" in urllib.parse.urlparse(url).path


# ------------------------------------------------------------ download ----


def _read_limited(resp, dest: Path) -> int:
    size = 0
    with dest.open("wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_ZIP_BYTES:
                raise SubmissionError(
                    f"the zip is larger than {MAX_ZIP_BYTES // (1024 * 1024)} MB"
                )
            out.write(chunk)
    return size


def check_public_repository(url: str) -> None:
    """Reject a zip whose repository does not answer an anonymous request: private, or not there.

    arduino-app-cli downloads the zip without credentials, and the index links the
    README in the repository: both need a public repository.
    """
    owner, repo = GH_RELEASE_RE.match(url).groups()[:2]
    page = f"https://github.com/{owner}/{repo}"
    try:
        fetch(page)
    except NotFound:
        raise SubmissionError(
            f"the repository {page} is private or does not exist. A brick must be in a public repository: "
            "boards download the zip without credentials. Make the repository public and open a new submission"
        )


def check_release(cfg: dict, url: str) -> None:
    """The zip must be the release, tagged with the version, of the repository the brick declares."""
    owner, repo, tag, _ = GH_RELEASE_RE.match(url).groups()
    declared = cfg["brick_repo"].rstrip("/").removesuffix(".git")
    if declared.lower() != f"https://github.com/{owner}/{repo}".lower():
        raise SubmissionError(
            f"the zip is a release of `{owner}/{repo}`, but `brick_repo` is `{cfg['brick_repo']}`: a version is "
            "published from the repository of the brick, `brick_repo: https://github.com/<owner>/<repo>`"
        )
    tag = urllib.parse.unquote(tag)
    if tag != cfg["version"]:
        raise SubmissionError(
            f"the release tag `{tag}` is not the version `{cfg['version']}` of `brick_config.yaml`: the tag of a "
            "release is its version, as it is written there and without a prefix (`1.2.0`, not `v1.2.0`)"
        )


def download(url: str, dest: Path) -> int:
    """Download the zip without credentials, as the CLI does at install time."""
    req = urllib.request.Request(url, headers={"User-Agent": "app-bricks-registry-bot"})
    try:
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp:
            length = resp.headers.get("Content-Length")
            if length and int(length) > MAX_ZIP_BYTES:
                raise SubmissionError(
                    f"the zip is larger than {MAX_ZIP_BYTES // (1024 * 1024)} MB"
                )
            return _read_limited(resp, dest)
    except urllib.error.HTTPError as e:
        # 404: no release with that tag, or no asset with that name; any other status is GitHub's
        if e.code == 404:
            raise SubmissionError("the zip URL answered HTTP 404: the release or its asset does not exist")
        raise BotError(f"the zip URL answered HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise BotError(f"the zip cannot be downloaded: {e}")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------- license ----


def fetch(url: str) -> bytes:
    """The body of `url`. A failure is one of the bot: the caller catches `NotFound` when a 404 is the author's mistake."""
    req = urllib.request.Request(url, headers={"User-Agent": "app-bricks-registry-bot"})
    try:
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        raise (NotFound if e.code == 404 else BotError)(f"{url} answered HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError) as e:
        raise BotError(f"{url} cannot be read: {e}")


def check_osi_license(license_id: str) -> None:
    """`license` must be one SPDX identifier, current and OSI approved."""
    body = fetch(SPDX_LICENSES_URL)
    try:
        licenses = {entry["licenseId"]: entry for entry in json.loads(body)["licenses"]}
    except (ValueError, KeyError, TypeError) as e:
        raise BotError(f"the SPDX license list at {SPDX_LICENSES_URL} cannot be read: {e!r}") from e
    entry = licenses.get(license_id)
    if entry is None:
        same = next((known for known in licenses if known.lower() == license_id.lower()), None)
        hint = f": write it as `{same}`" if same else ", such as `MIT` or `MPL-2.0`; an expression of several is not accepted"
        raise SubmissionError(f"`license: {license_id}` is not an SPDX identifier{hint} ({LICENSE_DOCS})")
    if entry.get("isDeprecatedLicenseId"):
        current = [f"`{known}`" for known in (f"{license_id}-only", f"{license_id}-or-later") if known in licenses]
        hint = ": use " + " or ".join(current) if current else ""
        raise SubmissionError(f"`license: {license_id}` is a deprecated SPDX identifier{hint} ({LICENSE_DOCS})")
    if not entry.get("isOsiApproved"):
        raise SubmissionError(
            f"`license: {license_id}` is not approved by the Open Source Initiative: a brick is published under "
            f"an OSI approved license ({LICENSE_DOCS})"
        )


def check_license(cfg: dict, url: str) -> None:
    """`license` is OSI approved and is the one the repository declares at the tag of the release.

    The declaration of `brick_config.yaml` is the reference: the text of a
    `LICENSE` file is the author's responsibility and is not read. The zip is
    an asset the author uploads, so its `license` is compared with the one of
    `src/<namespace>/<brick_name>/brick_config.yaml` in the repository at the tag: who
    looks at the source of that version finds the license the registry lists.
    """
    declared = cfg["license"]
    check_osi_license(declared)
    owner, repo, tag, _ = GH_RELEASE_RE.match(url).groups()
    path = f"src/{cfg['namespace']}/{cfg['brick_name']}/brick_config.yaml"
    where = f"`{path}` of `{owner}/{repo}` at tag `{urllib.parse.unquote(tag)}`"
    raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/refs/tags/{tag}/{path}"
    try:
        body = fetch(raw_url)
    except NotFound:
        raise SubmissionError(f"{where} is not there: the zip of a release holds the brick as it is at its tag")
    try:
        in_repo = yaml.safe_load(body.decode("utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise SubmissionError(f"{where} cannot be parsed: {e}")
    in_repo = str(in_repo.get("license") or "").strip() if isinstance(in_repo, dict) else ""
    if in_repo != declared:
        raise SubmissionError(
            f"the zip declares `license: {declared}`, but {where} declares "
            + (f"`license: {in_repo}`" if in_repo else "no `license`")
            + ": the zip of a release holds the brick as it is at its tag"
        )


# ----------------------------------------------------------------- zip ----


@dataclass
class ZipLayout:
    """Where the repository tree sits in the zip and what it contains."""

    prefix: str  # single top-level folder wrapping the tree ("" when the tree is at the zip root)
    namespace: str  # the only folder under src/
    brick_name: str  # the only folder under src/<namespace>/
    files: list[str]  # file paths relative to the repository tree
    examples: list[str]  # folder names under examples/

    @property
    def brick_rel(self) -> str:
        """The brick module, relative to the repository tree: what the CLI installs."""
        return f"src/{self.namespace}/{self.brick_name}"

    @property
    def compose_files(self) -> list[str]:
        """The compose files of the brick, relative to the repository tree: `brick_compose.yaml`
        first, then the board variants `brick_compose.<board>.yaml`, which arduino-app-cli runs
        instead of it on that board."""
        base = f"{self.brick_rel}/{COMPOSE_FILE}"
        variants = sorted(
            f for f in self.files
            if f.startswith(f"{self.brick_rel}/") and COMPOSE_VARIANT_RE.match(f[len(self.brick_rel) + 1:])
        )
        return ([base] if base in self.files else []) + variants

    @property
    def has_api_docs(self) -> bool:
        return API_DOCS_FILE in self.files

    def root_dir(self, extract_dir: Path) -> Path:
        """The repository tree once the zip is extracted in `extract_dir`."""
        return extract_dir / self.prefix if self.prefix else extract_dir

    def brick_dir(self, extract_dir: Path) -> Path:
        return self.root_dir(extract_dir) / self.brick_rel



def extra_entries(files: list[str], brick_rel: str) -> list[str]:
    """What the zip holds outside the release layout: top-level folders as `name/`, other files by path."""
    extra = set()
    for f in files:
        if f in (LICENSE_FILE, API_DOCS_FILE) or f.startswith((f"{brick_rel}/", "examples/")):
            continue
        top, _, rest = f.partition("/")
        # inside docs/ only API.md belongs: name the file, not the folder
        extra.add(f if not rest or top == "docs" else f"{top}/")
    return sorted(extra)


def inspect_zip(zip_path: Path, extract_to: Path) -> ZipLayout:
    """Validate the archive and extract it safely.

    The zip holds the release layout and nothing else: exactly one
    src/<namespace>/<brick_name>/ folder with the required files (README.md among them)
    and, optional, examples/<name>/ folders (App Lab apps), docs/API.md and
    LICENSE. It is what arduino-app-cli extracts on the board: the rest of
    the repository (its README.md, .github/, tests, tools, ...) stays out, and
    a zip with anything else is rejected. The layout is at the zip root, or
    inside one top-level folder.
    """
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile:
        raise SubmissionError("the file is not a valid zip archive")
    with zf:
        # before anything is decompressed: testzip below reads every file
        largest = max(zf.infolist(), key=lambda i: i.file_size, default=None)
        if largest is not None and largest.file_size > MAX_EXTRACTED_FILE_BYTES:
            raise SubmissionError(
                f"`{largest.filename}` is {human_size(largest.file_size)} once extracted: a file in the zip can be "
                f"at most {human_size(MAX_EXTRACTED_FILE_BYTES)}"
            )
        extracted = sum(i.file_size for i in zf.infolist())
        if extracted > MAX_EXTRACTED_BYTES:
            raise SubmissionError(
                f"the zip is {human_size(extracted)} once extracted: the limit is {human_size(MAX_EXTRACTED_BYTES)}"
            )
        try:
            if zf.testzip() is not None:
                raise SubmissionError("the zip archive is corrupt")
        except (RuntimeError, NotImplementedError) as e:
            # an encrypted entry, or a compression method zipfile cannot read
            raise SubmissionError(
                f"the zip cannot be read: {e}. Build it without a password and with the standard (deflate) compression"
            )
        except (zlib.error, EOFError):
            # testzip turns a CRC mismatch into a file name, not a broken or truncated stream
            raise SubmissionError("the zip archive is corrupt")
        entries: list[tuple[list[str], bool]] = []  # (path parts, is_dir)
        for info in zf.infolist():
            name = info.filename
            if name.startswith("/") or name.startswith("\\") or ".." in Path(name).parts or ":" in name.split("/")[0]:
                raise SubmissionError(f"unsafe path in the zip: `{name}`")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise SubmissionError(f"symlinks are not allowed in the zip: `{name}`")
            parts = [p for p in name.split("/") if p]
            if not parts:
                continue
            if "__MACOSX" in parts or "__pycache__" in parts:
                offender = "__MACOSX" if "__MACOSX" in parts else "__pycache__"
                raise SubmissionError(f"remove `{offender}` from the zip (`{name}`)")
            if not info.is_dir() and (info.external_attr >> 16) & 0o111:
                raise SubmissionError(f"executable files are not allowed in the zip: `{name}`")
            entries.append((parts, info.is_dir()))

        roots = {parts[0] for parts, _ in entries}
        if "src" in roots:
            prefix = ""
        elif len(roots) == 1 and any(len(parts) > 1 for parts, _ in entries):
            prefix = next(iter(roots))
        else:
            raise SubmissionError(
                "the zip must contain the brick repository tree, with a `src/<namespace>/<brick_name>/` folder, either at the "
                "zip root or inside one top-level folder; found at the root: " + ", ".join(sorted(roots) or ["nothing"])
            )
        rel = [(parts[1:] if prefix else parts, is_dir) for parts, is_dir in entries]
        rel = [(parts, is_dir) for parts, is_dir in rel if parts]
        files = ["/".join(parts) for parts, is_dir in rel if not is_dir]

        if not any(parts[0] == "src" for parts, _ in rel):
            where = f" inside `{prefix}/`" if prefix else ""
            raise SubmissionError(
                f"no `src/<namespace>/<brick_name>/` folder found in the zip{where}; the zip must hold the brick repository "
                "tree, with the brick module under `src/`"
            )
        loose = sorted("/".join(parts) for parts, is_dir in rel if parts[0] == "src" and len(parts) == 2 and not is_dir)
        if loose:
            raise SubmissionError(
                "`src/` must contain only the namespace folder, found the file(s): " + ", ".join(f"`{f}`" for f in loose)
            )
        namespaces = {parts[1] for parts, _ in rel if len(parts) > 1 and parts[0] == "src"}
        if len(namespaces) > 1:
            raise SubmissionError(
                "`src/` must contain exactly one namespace folder, found: " + ", ".join(sorted(namespaces))
            )
        namespace = next(iter(namespaces))
        problem = identifier_problem("the namespace folder", namespace) or reserved_name_problem(
            "the namespace folder", namespace
        )
        if problem:
            raise SubmissionError(f"{problem} (`src/{namespace}/`)")
        loose = sorted(
            "/".join(parts) for parts, is_dir in rel if parts[0] == "src" and len(parts) == 3 and not is_dir
        )
        if loose:
            raise SubmissionError(
                f"`src/{namespace}/` must contain only the brick folder, found the file(s): "
                + ", ".join(f"`{f}`" for f in loose)
                + ". The brick module goes in `src/<namespace>/<brick_name>/`, the two parts of the `id`"
            )
        brick_names = {parts[2] for parts, _ in rel if len(parts) > 2 and parts[0] == "src"}
        if not brick_names:
            raise SubmissionError(
                f"no brick folder found in `src/{namespace}/`: the brick module goes in "
                "`src/<namespace>/<brick_name>/`, the two parts of the `id`"
            )
        if len(brick_names) > 1:
            raise SubmissionError(
                f"`src/{namespace}/` must contain exactly one brick folder, found: " + ", ".join(sorted(brick_names))
            )
        brick_name = next(iter(brick_names))
        brick_rel = f"src/{namespace}/{brick_name}"
        problem = identifier_problem("the brick folder", brick_name)
        if problem:
            raise SubmissionError(f"{problem} (`{brick_rel}/`)")
        for required in REQUIRED_BRICK_FILES:
            if f"{brick_rel}/{required}" not in files:
                raise SubmissionError(f"`{brick_rel}/{required}` is missing from the zip")
        if any(parts[:4] == ["src", namespace, brick_name, "examples"] for parts, _ in rel):
            raise SubmissionError(
                f"`{brick_rel}/examples/` is not part of the module: move `examples/` to the repository root, "
                "next to `src/`"
            )
        misnamed = sorted(f for f in files if f.lower() == API_DOCS_FILE.lower() and f != API_DOCS_FILE)
        if misnamed:
            raise SubmissionError(
                f"`{misnamed[0]}` must be named `{API_DOCS_FILE}`, with this exact case: App Lab reads the API "
                "documentation from that path and file names are case-sensitive on the board"
            )

        extra = extra_entries(files, brick_rel)
        if extra:
            raise SubmissionError(
                "the zip holds files outside the release layout: " + ", ".join(f"`{e}`" for e in extra) + ". "
                "A release zip holds only `src/<namespace>/<brick_name>/`, `examples/`, `docs/API.md` and `LICENSE`: build it with the release workflow of the registry (`templates/release.yml`), which leaves the rest of the repository out"
            )

        examples = sorted({parts[1] for parts, _ in rel if len(parts) > 2 and parts[0] == "examples"})
        for example in examples:
            problem = example_problem(example, files)
            if problem:
                raise SubmissionError(problem)

        zf.extractall(extract_to)
    return ZipLayout(prefix=prefix, namespace=namespace, brick_name=brick_name, files=files, examples=examples)


# ----------------------------------------------------------- antimalware ----

# The limits are raised above clamscan's defaults (25 MB per file, 100 MB per
# scan) and stay at or above MAX_EXTRACTED_FILE_BYTES and MAX_EXTRACTED_BYTES,
# so that no file of an accepted zip is skipped unscanned.
CLAMSCAN_LIMITS = ("--max-filesize=100M", "--max-scansize=400M", "--max-files=50000")
CLAMSCAN_TIMEOUT_S = 600
FP_REPORT_URL = "https://www.clamav.net/reports/fp"
# Docker mode: the directory holding the zip and the extracted tree is mounted
# read-only at this path in the container; clamscan prints container paths.
CONTAINER_SCAN_DIR = "/scan"
FRESHCLAM_FAILED = "freshclam failed: scanning with the signatures of the image"
VERSION_LINE_RE = re.compile(r"^ClamAV [^/\s]+/", re.MULTILINE)


@dataclass
class Scanner:
    """How to run clamscan: a local executable, or the ClamAV image through Docker."""

    clamscan: str | None = None  # direct mode: clamscan executable
    database: str | None = None  # direct mode: --database directory
    image: str | None = None  # Docker mode: e.g. clamav/clamav:stable (signatures in the image)
    freshclam: bool = False  # Docker mode: update the signatures in the container before scanning
    pull_dir: Path | None = None  # Docker mode: status files of the background `docker pull`
    pull_timeout: float = 300.0


@dataclass
class ScanResult:
    engine: str  # "ClamAV 1.4.3"
    signatures: str  # "daily 28180 (Wed Nov 11 07:24:27 2026)", or "version unknown"
    files: int  # files clamscan scanned: the zip and every extracted file
    seconds: float
    pull_seconds: float | None = None  # Docker mode: background pull, start to done
    wait_seconds: float | None = None  # Docker mode: time the scan waited for the pull
    note: str = ""  # Docker mode with freshclam: outcome of the signature update
    warning: bool = False  # the note is a warning for the reviewer (freshclam failed)


def _clamscan_cmd(clamscan: str, database: str | None) -> list[str]:
    return [clamscan, *([f"--database={database}"] if database else [])]


def parse_version(out: str) -> tuple[str, str]:
    """(engine, signatures) from a `clamscan --version` line: `ClamAV 1.4.3/28180/Wed Nov 11 07:24:27 2026`."""
    m = VERSION_LINE_RE.search(out)
    if not m:
        return "ClamAV (version unknown)", "version unknown"
    line = out[m.start():].splitlines()[0].strip()
    engine, _, rest = line.partition("/")
    daily, _, date = rest.partition("/")
    return engine.strip(), (f"daily {daily} ({date.strip()})" if daily else "version unknown")


def clamav_version(clamscan: str, database: str | None) -> tuple[str, str]:
    """(engine, signatures) of a local clamscan."""
    try:
        out = subprocess.run(
            [*_clamscan_cmd(clamscan, database), "--version"],
            capture_output=True, text=True, timeout=60, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise BotError(f"`{clamscan} --version` failed: {e}")
    return parse_version(out)


def _read_float(path: Path) -> float | None:
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        return None


def wait_for_pull(image: str, pull_dir: Path, timeout: float) -> tuple[float | None, float]:
    """Wait for the background `docker pull` started by the workflow: (pull seconds, seconds waited).

    The pull writes, in `pull_dir`: `started` and `finished` (epoch seconds),
    `pull.log`, `pid` and, last, `exit_code`. A failed, dead or late pull is a BotError.
    """
    start = time.monotonic()
    exit_file = pull_dir / "exit_code"
    pid = _read_float(pull_dir / "pid")

    def log_tail() -> str:
        try:
            lines = (pull_dir / "pull.log").read_text(errors="replace").strip().splitlines()
        except OSError:
            return "no log"
        return lines[-1] if lines else "empty log"

    while not exit_file.exists():
        if pid is not None:
            try:
                os.kill(int(pid), 0)
            except ProcessLookupError:
                if not exit_file.exists():  # it may have written the file just before exiting
                    raise BotError(f"the background pull of `{image}` died without an exit code ({log_tail()})")
                break
            except OSError:
                pass  # not ours to signal (PermissionError): rely on the timeout
        if time.monotonic() - start > timeout:
            raise BotError(f"the ClamAV image `{image}` was not pulled within {timeout:.0f} s ({log_tail()})")
        time.sleep(0.2)
    waited = time.monotonic() - start
    code = exit_file.read_text().strip()
    if code != "0":
        raise BotError(f"pulling the ClamAV image `{image}` failed (exit code {code or 'unknown'}): {log_tail()}")
    started, finished = _read_float(pull_dir / "started"), _read_float(pull_dir / "finished")
    pulled = finished - started if started is not None and finished is not None else None
    return pulled, waited


def _docker_cmd(scanner: Scanner, host_root: Path, clamscan_args: list[str], name: str) -> list[str]:
    """`docker run` of clamscan in the ClamAV image, the scanned directory mounted read-only.

    One container prints `clamscan --version` (no signature load) then scans:
    the signatures are loaded once. With freshclam it updates the signatures
    first and falls back to those of the image if the mirror fails.
    """
    script = 'clamscan --version || exit 2; exec clamscan "$@"'
    if scanner.freshclam:
        script = f'freshclam --stdout >&2 || echo "{FRESHCLAM_FAILED}" >&2; ' + script
    return [
        "docker", "run", "--rm", "--name", name,
        # no network unless freshclam needs it
        *([] if scanner.freshclam else ["--network", "none"]),
        "--mount", f"type=bind,src={host_root},dst={CONTAINER_SCAN_DIR},readonly",
        "--entrypoint", "sh",
        str(scanner.image),
        "-c", script, "sh", *clamscan_args,
    ]


def scan_for_malware(scanner: Scanner, zip_path: Path, extract_dir: Path) -> ScanResult:
    """Scan the zip as downloaded (ClamAV opens archives itself) and its extracted tree.

    A detection is a SubmissionError listing signature and path of each file;
    clamscan failing (exit code 2 without detections, or not runnable) and, in
    Docker mode, the image pull failing are a BotError.
    """
    options = ["--recursive", "--infected", *CLAMSCAN_LIMITS]
    pulled = waited = None
    if scanner.image:
        if scanner.pull_dir is not None:
            pulled, waited = wait_for_pull(scanner.image, scanner.pull_dir, scanner.pull_timeout)
        host_root = Path(os.path.commonpath([zip_path.resolve(), extract_dir.resolve()]))

        def to_container(p: Path) -> str:
            return f"{CONTAINER_SCAN_DIR}/{p.resolve().relative_to(host_root).as_posix()}"

        def to_host(p: str) -> Path:
            if p == CONTAINER_SCAN_DIR or p.startswith(CONTAINER_SCAN_DIR + "/"):
                return host_root / p[len(CONTAINER_SCAN_DIR) + 1:]
            return Path(p)

        name = f"clamscan-{os.getpid()}-{int(time.time())}"
        cmd = _docker_cmd(scanner, host_root, [*options, to_container(zip_path), to_container(extract_dir)], name)
        engine = signatures = ""
    else:
        engine, signatures = clamav_version(str(scanner.clamscan), scanner.database)
        cmd = [*_clamscan_cmd(str(scanner.clamscan), scanner.database), *options, str(zip_path), str(extract_dir)]
        to_host = Path
        name = ""
    start = time.monotonic()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=CLAMSCAN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        if name:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        raise BotError(f"clamscan did not finish within {CLAMSCAN_TIMEOUT_S} s")
    except (OSError, subprocess.SubprocessError) as e:
        raise BotError(f"clamscan could not run: {e}")
    seconds = time.monotonic() - start
    note = ""
    warning = False
    if scanner.image:
        engine, signatures = parse_version(proc.stdout)
        if scanner.freshclam:
            warning = FRESHCLAM_FAILED in proc.stderr
            note = (
                f"⚠️ signature update failed, scanned with the signatures of the image `{scanner.image}`"
                if warning
                else "signatures updated with freshclam"
            )
    found = []
    for line in proc.stdout.splitlines():
        if not line.endswith(" FOUND") or ": " not in line:
            continue
        raw, signature = line[: -len(" FOUND")].rsplit(": ", 1)
        path = to_host(raw)
        if path == zip_path or path.resolve() == zip_path.resolve():
            where = "the zip itself"
        else:
            try:
                where = "`" + path.resolve().relative_to(extract_dir.resolve()).as_posix().replace("`", "'") + "`"
            except ValueError:
                where = "`" + path.name.replace("`", "'") + "`"
        found.append(f"{where}: {signature}")
    if found:
        raise SubmissionError(
            f"the antimalware scan ({engine}, signatures {signatures}) found threats in the zip: "
            + "; ".join(found)
            + ". If you believe this is a false positive, report it to ClamAV "
            f"({FP_REPORT_URL}) and ask a maintainer in a comment on this issue"
        )
    if proc.returncode != 0:
        detail = [
            line for line in (proc.stderr.strip() or proc.stdout.strip()).splitlines() if line != FRESHCLAM_FAILED
        ][-1:] or ["no output"]
        raise BotError(f"clamscan exited with code {proc.returncode}: {detail[0]}")
    m = re.search(r"^Scanned files: (\d+)$", proc.stdout, re.MULTILINE)
    result = ScanResult(
        engine=engine, signatures=signatures, files=int(m.group(1)) if m else -1, seconds=seconds,
        pull_seconds=pulled, wait_seconds=waited, note=note, warning=warning,
    )
    print(f"antimalware: {engine}, signatures {signatures}; {scan_timings(result)}")
    return result


def scan_timings(scan: ScanResult) -> str:
    parts = []
    if scan.pull_seconds is not None:
        parts.append(f"image pull {scan.pull_seconds:.1f} s")
    if scan.wait_seconds is not None:
        parts.append(f"waited for the pull {scan.wait_seconds:.1f} s")
    parts.append(f"scan {scan.seconds:.1f} s")
    return ", ".join(parts)


def antimalware_text(scan: ScanResult | None, log_url: str | None = None) -> str:
    """The Antimalware row of the pull request: engine, signatures, files scanned, timings, note and log link."""
    log = f" · [scan log]({log_url})" if log_url else ""
    if scan is None:
        return "not scanned (`--no-scan`)" + log
    files = f"{scan.files} files scanned" if scan.files >= 0 else "files scanned: unknown"
    text = (
        f"{scan.engine}, signatures {scan.signatures}: no threats found "
        f"({files}: the zip and its extracted tree; {scan_timings(scan)})"
    )
    return text + (f"; {scan.note}" if scan.note else "") + log


def signatures_date(signatures: str) -> str:
    """`Wed Nov 11 07:24:27 2026` out of `daily 28180 (Wed Nov 11 07:24:27 2026)`, else the text as it is."""
    m = re.fullmatch(r"daily \S+ \((.+)\)", signatures)
    return m.group(1) if m else signatures


# ------------------------------------------------------------- compose ----


COMPOSE_FILE = "brick_compose.yaml"
# brick_compose.<board>.yaml: the compose arduino-app-cli runs on that board instead of the base one.
COMPOSE_VARIANT_RE = re.compile(r"^brick_compose\.([^/]+)\.yaml$")


def compose_board(compose: str) -> str | None:
    """The board of a `brick_compose.<board>.yaml` file name, None for the base compose."""
    m = COMPOSE_VARIANT_RE.match(compose)
    return m.group(1) if m else None


@dataclass
class Container:
    """One service of a compose file of the brick, its image split into repository, tag and digest."""

    service: str
    repository: str  # with the registry host, when there is one
    tag: str | None
    digest: str  # sha256:<64 hex>
    ports: list[str] = field(default_factory=list)  # `ports` of the service, as written
    host_network: bool = False  # `network_mode: host`: every port it listens on is on the host
    compose: str = COMPOSE_FILE  # name of the compose file the service is in

    @property
    def image(self) -> str:
        """The full image reference, `repo[:tag]@sha256:<digest>`."""
        return f"{self.repository}{f':{self.tag}' if self.tag else ''}@{self.digest}"



def split_image(service: str, image: str, where: str) -> Container:
    """Split `repo[:tag]@sha256:<digest>`; reject an image that is not pinned by digest."""
    if "$" in image:
        raise SubmissionError(
            f"service `{service}` in `{where}`: image `{image}` uses variable interpolation, which cannot be "
            "verified; write the full image reference, pinned by digest"
        )
    if "@" not in image:
        raise SubmissionError(
            f"service `{service}` in `{where}`: image `{image}` is not pinned by digest; use "
            "`<image>@sha256:<digest>` or `<image>:<tag>@sha256:<digest>` (see `docs/brick-repository.md` in the registry for how to get "
            "the digest)"
        )
    name, digest = image.rsplit("@", 1)
    if not IMAGE_DIGEST_RE.match(digest):
        raise SubmissionError(
            f"service `{service}` in `{where}`: image `{image}` has a malformed digest `{digest}`; expected "
            "`sha256:` followed by 64 lowercase hexadecimal characters"
        )
    repository, tag = name, None
    # a colon after the last slash starts the tag; before it, it is the port of the registry host
    if ":" in name.rsplit("/", 1)[-1]:
        repository, tag = name.rsplit(":", 1)
    if not IMAGE_REPO_RE.match(repository) or (tag is not None and not IMAGE_TAG_RE.match(tag)):
        raise SubmissionError(
            f"service `{service}` in `{where}`: `{image}` is not a valid image reference "
            "(`[registry/]repository[:tag]@sha256:<digest>`, repository in lowercase)"
        )
    return Container(service=service, repository=repository, tag=tag, digest=digest)


def compose_port(port) -> str:
    """A `ports` entry as text: the short syntax as written, the long one as `[host_ip:]published:target[/protocol]`."""
    if isinstance(port, dict):
        text = ":".join(str(port[k]) for k in ("host_ip", "published", "target") if port.get(k) not in (None, ""))
        return text + (f"/{port['protocol']}" if port.get("protocol") else "")
    return str(port)


def read_compose(path: Path, where: str) -> list[Container]:
    """The services of one compose file of the brick, in file order, each image pinned by digest.

    A third-party brick runs only published images whose bytes are fixed by a
    digest: no `build:` section, no variable interpolation in `image`.
    """
    try:
        compose = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise SubmissionError(f"`{where}` cannot be parsed: {e}")
    services = compose.get("services") if isinstance(compose, dict) else None
    if not isinstance(services, dict) or not services:
        raise SubmissionError(f"`{where}` must be a YAML mapping with a non-empty `services` mapping")
    containers = []
    for service, spec in services.items():
        service = str(service)
        if not COMPOSE_SERVICE_RE.match(service):
            raise SubmissionError(f"service name `{service}` in `{where}` must match [a-zA-Z0-9._-]")
        if spec is not None and not isinstance(spec, dict):
            raise SubmissionError(f"service `{service}` in `{where}` must be a mapping")
        spec = spec or {}
        if "build" in spec:
            raise SubmissionError(
                f"service `{service}` in `{where}`: `build` is not allowed, publish an image and pin it by digest"
            )
        image = spec.get("image")
        if image is None:
            raise SubmissionError(
                f"service `{service}` in `{where}` has no `image`; publish an image and pin it by digest"
            )
        if not isinstance(image, str) or not image.strip():
            raise SubmissionError(f"service `{service}` in `{where}`: `image` must be a non-empty string")
        container = split_image(service, image.strip(), where)
        ports = spec.get("ports") or []
        container.ports = [compose_port(p) for p in (ports if isinstance(ports, list) else [ports])]
        container.host_network = spec.get("network_mode") == "host"
        container.compose = path.name
        containers.append(container)
    return containers


def by_compose(containers: list[Container]) -> dict[str, list[Container]]:
    """The containers grouped by compose file, in the order the files were read."""
    groups: dict[str, list[Container]] = {}
    for c in containers:
        groups.setdefault(c.compose, []).append(c)
    return groups


def compose_label(compose: str) -> str:
    """`brick_compose.unoq.yaml` (runs on unoq instead of `brick_compose.yaml`)."""
    board = compose_board(compose)
    return md_code(compose) + (f" (runs on {md_code(board)} instead of `{COMPOSE_FILE}`)" if board else "")


# -------------------------------------------------------------- config ----


def semver_key(version: str) -> tuple:
    m = SEMVER_RE.match(version)
    if not m:
        raise SubmissionError(
            f"`version: {version}` is not a semantic version (MAJOR.MINOR.PATCH)"
        )
    major, minor, patch, pre = m.groups()
    # a pre-release sorts before the release of the same number
    return (int(major), int(minor), int(patch), 0 if pre else 1, pre or "")


def read_config(brick_dir: Path, ns_folder: str, top: str, submitter: str) -> dict:
    try:
        cfg = yaml.safe_load(
            (brick_dir / "brick_config.yaml").read_text(encoding="utf-8")
        )
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise SubmissionError(f"`brick_config.yaml` cannot be parsed: {e}")
    if not isinstance(cfg, dict):
        raise SubmissionError("`brick_config.yaml` must be a YAML mapping")

    missing = [k for k in REQUIRED_FIELDS if not str(cfg.get(k) or "").strip()]
    if missing:
        raise SubmissionError(
            "`brick_config.yaml` is missing required fields: "
            + ", ".join(f"`{k}`" for k in missing)
        )

    brick_id = str(cfg["id"]).strip()
    if brick_id.count(":") != 1:
        raise SubmissionError(
            f"`id: {brick_id}` must have the form `<namespace>:<brick_name>`"
        )
    ns, brick_name = brick_id.split(":")
    problem = identifier_problem("namespace", ns) or identifier_problem("brick name", brick_name)
    if problem:
        raise SubmissionError(problem)
    if ns == "arduino":
        raise SubmissionError("the `arduino` namespace is reserved")
    problem = reserved_name_problem("namespace", ns)
    if problem:
        raise SubmissionError(problem)
    # namespace and brick name are imposed: the folders are the two parts of the id,
    # and the Python module apps import is <namespace>.<brick_name>
    if ns != ns_folder:
        raise SubmissionError(
            f"namespace `{ns}` in the id does not match the folder `src/{ns_folder}/` in the zip: "
            "the brick module goes in `src/<namespace>/<brick_name>/`, the two parts of the `id`"
        )
    if brick_name != top:
        raise SubmissionError(
            f"brick name `{brick_name}` in the id does not match the folder `src/{ns_folder}/{top}/` in the zip: "
            "the brick module goes in `src/<namespace>/<brick_name>/`, the two parts of the `id`"
        )

    handle = str(cfg["author_handle"]).strip().lstrip("@")
    if not HANDLE_RE.match(handle):
        raise SubmissionError(f"`author_handle: {handle}` is not a GitHub login")
    if handle.lower() != submitter.lower():
        raise SubmissionError(
            f"`author_handle: {handle}` does not match the submitter's GitHub login `{submitter}`; "
            "the submission must be opened by the `author_handle` login"
        )

    version = str(cfg["version"]).strip()
    semver_key(version)
    # optional and free: any non-empty value is kept as it is, no list of accepted values
    category = str(cfg.get("category") or "").strip() or None
    repo = str(cfg["brick_repo"]).strip()
    if urllib.parse.urlparse(repo).scheme != "https":
        raise SubmissionError(f"`brick_repo: {repo}` must be an HTTPS URL")

    variables = cfg.get("variables") or []
    if not isinstance(variables, list):
        raise SubmissionError("`variables` must be a list")
    for v in variables:
        if not isinstance(v, dict) or not v.get("name") or not v.get("description"):
            raise SubmissionError(
                f"every variable needs `name` and `description`: {v!r}"
            )

    min_cli = cfg.get("min_app_cli")
    if min_cli is not None:
        semver_key(str(min_cli))

    compatibility = read_compatibility_fields(cfg)
    devices = cfg.get("required_devices")
    if devices is not None and (
        not isinstance(devices, list) or not devices or not all(d in DEVICE_CLASSES for d in devices)
    ):
        raise SubmissionError(
            "`required_devices` must be a non-empty list of " + ", ".join(f"`{d}`" for d in DEVICE_CLASSES)
            + "; omit the field when the brick uses no device"
        )
    if cfg.get("mount_devices_into_container") is not None and not isinstance(cfg["mount_devices_into_container"], bool):
        raise SubmissionError("`mount_devices_into_container` must be `true` or `false`")

    return {
        "id": brick_id,
        "namespace": ns,
        "brick_name": brick_name,
        "version": version,
        "name": str(cfg["name"]).strip(),
        "description": str(cfg["description"]).strip(),
        "category": category,
        "author": str(cfg["author"]).strip(),
        "author_handle": handle,
        "brick_repo": repo,
        "min_app_cli": str(min_cli).strip() if min_cli is not None else None,
        "license": str(cfg["license"]).strip(),
        "compatibility": compatibility,
        "rest": {k: v for k, v in cfg.items() if k not in CORE_FIELDS},
    }


def _string_list(cfg: dict, key: str) -> list[str]:
    value = cfg[key]
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v.strip() for v in value):
        raise SubmissionError(f"`{key}` must be a non-empty list of strings")
    return [v.strip() for v in value]


def read_compatibility_fields(cfg: dict) -> dict:
    """Check the shape of the optional compatibility fields and return the present ones, in a fixed order."""
    out: dict = {}
    for key in COMPATIBILITY_FIELDS:
        if cfg.get(key) is None:
            continue
        value = cfg[key]
        if key in ("supported_boards", "requires_services", "ai_frameworks_compatibility"):
            out[key] = _string_list(cfg, key)
        elif key == "ports":
            if not isinstance(value, list) or not value or not all(
                isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 65535 for v in value
            ):
                raise SubmissionError("`ports` must be a non-empty list of integers between 1 and 65535")
            out[key] = list(value)
        elif key in ("requires_display", "model"):
            if not isinstance(value, str) or not value.strip():
                raise SubmissionError(f"`{key}` must be a non-empty string")
            out[key] = value.strip()
        elif key == "model_by_boards":
            if not isinstance(value, list) or not value or not all(
                isinstance(v, dict) and str(v.get("platform") or "").strip() and str(v.get("model") or "").strip()
                for v in value
            ):
                raise SubmissionError("`model_by_boards` must be a non-empty list of `{platform, model}` entries")
            out[key] = [{"platform": str(v["platform"]).strip(), "model": str(v["model"]).strip()} for v in value]
    unknown = [b for b in out.get("supported_boards", []) if b not in BOARDS]
    if unknown:
        raise SubmissionError(
            "`supported_boards` has unknown board(s) " + ", ".join(f"`{b}`" for b in unknown)
            + ": the boards are " + ", ".join(f"`{b}`" for b in BOARDS)
        )
    return out


def format_field(key: str, value) -> str:
    """One-line rendering of a compatibility field for comments and summaries."""
    if key == "model_by_boards":
        return ", ".join(f"{v['platform']}: {v['model']}" for v in value)
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


FIELD_LABELS = {
    "supported_boards": "Supported boards",
    "requires_display": "Requires display",
    "ports": "Ports",
    "requires_services": "Requires services",
    "model": "Model",
    "model_by_boards": "Model by boards",
    "ai_frameworks_compatibility": "AI frameworks",
}
# brick_config.yaml keys of the App Lab brick format the bot accepts without
# checking them: never copied to the manifest nor shown in the pull request,
# and not reported as unknown.
DISPLAY_FIELDS = {
    "required_devices": "Required devices",
    "mount_devices_into_container": "Mount devices into container",
    "model_configuration_variables": "Model configuration variables",
}
# Other keys the bot knows (variables are counted in the pull request) and does
# not report as unknown.
KNOWN_FIELDS = ("variables", "icon", *DISPLAY_FIELDS)
# AI model attributes of the App Lab brick format that arduino-app-cli does not
# support yet for bricks of the registry (the catalog of models lists the Arduino
# bricks only). Accepted, pointed out to the reviewer, absent from the README.
UNSUPPORTED_FIELDS = ("model", "model_by_boards", "model_configuration_variables", "ai_frameworks_compatibility")
# Device classes App Lab knows, for `required_devices`.
DEVICE_CLASSES = ("camera", "microphone", "speaker")
# Board names arduino-app-cli knows, for `supported_boards`: a name outside this
# list would match no board, and the version would be offered nowhere.
BOARDS = ("unoq", "ventunoq")


def read_requirements(brick_dir: Path) -> list[str] | None:
    """The requirement lines of `requirements.txt`, comments and blank lines left out; None when there is none."""
    path = brick_dir / "requirements.txt"
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise SubmissionError(f"`src/{brick_dir.parent.name}/{brick_dir.name}/requirements.txt` is not UTF-8 text: {e}")
    return [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]


# ---------------------------------------------------------- namespace ----

OWNERS_FILE = "OWNERS"


@dataclass
class Owner:
    """One line of OWNERS: a GitHub account. The numeric id never changes and is what identifies it;
    the handle is the one the account had when the line was written."""

    id: int
    handle: str
    name: str = ""


@dataclass
class Namespace:
    """Who may publish in bricks/<name>/: the `owners` of OWNERS, or the claim of a free namespace."""

    name: str
    owners_path: Path
    owners: list[Owner]
    new: bool  # free namespace: the bot creates OWNERS with the submitter
    # handle OWNERS records for the submitter, when the account has another one today
    renamed_from: str | None = None


OWNER_RE = re.compile(r"^([1-9][0-9]*)\+(.+)$")


def read_owners(path: Path) -> list[Owner]:
    """Parse an OWNERS file: one `<account_id>+<github_handle>  <Author name>` per line, `#` comments
    and blank lines ignored. The name is free text and optional."""
    owners = []
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        account, *name = line.split(None, 1)
        m = OWNER_RE.match(account)
        if not m or not HANDLE_RE.match(m.group(2)):
            raise SubmissionError(
                f"`{path.parent.name}/{OWNERS_FILE}` line {n}: `{account}` is not `<account_id>+<github_handle>`; "
                "ask a maintainer"
            )
        owners.append(Owner(int(m.group(1)), m.group(2), name[0].strip() if name else ""))
    return owners


def owners_text(ns: str, owner: Owner) -> str:
    return (
        f"# Owners of the {ns} namespace: GitHub accounts allowed to publish and withdraw bricks under bricks/{ns}/.\n"
        "# Created by the registry bot; edited by maintainers.\n"
        "# One owner per line: <account_id>+<github_handle>  <Author name>\n"
        "# The account id identifies the owner: the handle is the one the account had when the line was written.\n"
        # the name is free text on one line; a `#` would start a comment
        f"{owner.id}+{owner.handle}  {' '.join(owner.name.replace('#', ' ').split())}\n"
    )


def find_owner(ns: str, owners_path: Path, submitter: str, submitter_id: int) -> tuple[list[Owner], Owner]:
    """The owners of the namespace and the one `submitter` is, else raise.

    The account id decides: a handle can be released and registered again by
    someone else, the id cannot. An owner whose account has a new handle is
    still the owner; an account with the handle of an owner and another id is
    not.
    """
    owners = read_owners(owners_path)
    if not owners:
        raise SubmissionError(f"namespace `{ns}` has an empty `bricks/{ns}/{OWNERS_FILE}`; ask a maintainer")
    for owner in owners:
        if owner.id == submitter_id:
            return owners, owner
    if any(o.handle.lower() == submitter.lower() for o in owners):
        raise SubmissionError(
            f"namespace `{ns}` belongs to another GitHub account that had the handle `@{submitter}` "
            f"(`bricks/{ns}/{OWNERS_FILE}`): an owner is recognised by the account id, not by the handle; "
            "ask a maintainer"
        )
    raise SubmissionError(
        f"namespace `{ns}` belongs to "
        + ", ".join(f"@{o.handle}" for o in owners)
        + f" (`bricks/{ns}/{OWNERS_FILE}`); ask a maintainer to add you"
    )


def renamed_from(owner: Owner, submitter: str) -> str | None:
    """The handle OWNERS records for the owner, when the account has another one today."""
    return owner.handle if owner.handle.lower() != submitter.lower() else None


def check_namespace(root: Path, ns: str, submitter: str, submitter_id: int) -> Namespace:
    """Return the namespace of a submission if `submitter` may publish in it, else raise.

    A namespace with an OWNERS file accepts its listed owners only, by account id.
    A namespace with no folder, or a folder with no OWNERS and no brick, is free:
    the submitter claims it. A folder with bricks and no OWNERS is an anomaly
    the bot does not resolve by itself.
    """
    ns_dir = root / "bricks" / ns
    owners_path = ns_dir / OWNERS_FILE
    if owners_path.is_file():
        owners, owner = find_owner(ns, owners_path, submitter, submitter_id)
        return Namespace(ns, owners_path, owners, new=False, renamed_from=renamed_from(owner, submitter))
    if ns_dir.is_dir() and any(ns_dir.glob("*/manifest.yaml")):
        raise SubmissionError(f"namespace `{ns}` has bricks but no `bricks/{ns}/{OWNERS_FILE}` file; ask a maintainer")
    return Namespace(ns, owners_path, [Owner(submitter_id, submitter)], new=True)


def claim_namespace(namespace: Namespace, cfg: dict) -> None:
    """Create OWNERS for a free namespace with the submitter as its only owner."""
    namespace.owners_path.parent.mkdir(parents=True, exist_ok=True)
    owner = namespace.owners[0]
    namespace.owners_path.write_text(
        owners_text(namespace.name, Owner(owner.id, cfg["author_handle"], cfg["author"])), encoding="utf-8"
    )


# ------------------------------------------------------------ manifest ----


def load_manifest(path: Path) -> dict | None:
    if not path.exists():
        return None
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SubmissionError(
            f"existing manifest `{path}` is not a mapping; ask a maintainer"
        )
    return data


def write_manifest(
    path: Path, cfg: dict, url: str, sha: str, size: int, issue: int, submitted_at: str
) -> str | None:
    """Write or update the manifest. Returns the newest version published before this one, if any.

    One manifest per brick. Versions need not be published in order (a fix on
    an older major is allowed): the only rule is that a version is published
    once. The `versions` list is kept sorted by semantic version, newest first.
    `author_handle` (who published the version) is recorded on every version
    entry. Who may publish is decided by the namespace OWNERS file
    (check_namespace), not by the handles of the previous versions.

    The `description` is recorded in full on every version entry, so none is
    lost when versions are published out of order or withdrawn: the index
    takes the one of the newest version.
    The `license` is recorded on every version entry too: a brick may change
    it from one version to the next.
    """
    existing = load_manifest(path) or {}
    versions = list(existing.get("versions") or [])
    published = [str(v["version"]) for v in versions]
    previous = max(published, key=semver_key) if published else None
    if cfg["version"] in published:
        raise SubmissionError(
            f"version `{cfg['version']}` is already published; a version is published once, bump it"
        )

    entry = {
        "version": cfg["version"],
        "description": cfg["description"],
        "license": cfg["license"],
        "url": url,
        "sha256": sha,
        "size": size,  # bytes of the zip; arduino-app-cli checks the download against it
    }
    if cfg["min_app_cli"]:
        entry["min_app_cli"] = cfg["min_app_cli"]
    for key in MANIFEST_VERSION_FIELDS:
        if key in cfg["compatibility"]:
            entry[key] = cfg["compatibility"][key]
    entry["author_handle"] = cfg["author_handle"]
    entry["submission_id"] = issue
    entry["submit_timestamp"] = submitted_at

    manifest = {
        "id": cfg["id"],
        "name": cfg["name"],
    }
    if cfg["category"]:
        manifest["category"] = cfg["category"]
    manifest["author"] = cfg["author"]
    manifest["brick_repo"] = cfg["brick_repo"]
    manifest["versions"] = sorted([entry] + versions, key=lambda v: semver_key(str(v["version"])), reverse=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# Written by the registry bot from the submitted zip. Do not edit by hand.\n"
    )
    path.write_text(
        header
        + yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True, width=120),
        encoding="utf-8",
    )
    return previous


# ------------------------------------------------------- pull request ----

OMITTED = "_omitted_"
MISSING_FIELD = "_missing field_"  # an optional brick_config.yaml field not declared (Compatibility table)
# GitHub rejects a pull request body over 65536 characters, collapsed sections
# included; the summary is kept under this, leaving room for the footer.
MAX_SUMMARY_CHARS = 55000
MAX_LISTED_FILES = 200
NOTES_MAX_CHARS = 5000


def md_cell(text) -> str:
    """Text for a markdown table cell: one line, `|` escaped (also inside code spans, as GFM requires)."""
    return " ".join(str(text).split()).replace("|", "\\|")


def md_code(text) -> str:
    """Inline code span; backticks in the value become quotes so that the span cannot break."""
    return f"`{str(text).replace('`', chr(39))}`"


def md_table(header: list[str], rows: list[list[str]]) -> list[str]:
    """A GFM table; every cell escaped by the caller with md_cell."""
    return [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in header) + " |",
        *("| " + " | ".join(row) + " |" for row in rows),
    ]


def human_size(size: int) -> str:
    """Bytes as `812 B`, `7.9 KB` or `1.4 MB` (binary multiples, one decimal)."""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def unknown_keys(cfg: dict) -> list[str]:
    """brick_config.yaml keys the bot does not recognise."""
    return [k for k in cfg["rest"] if k not in COMPATIBILITY_FIELDS and k not in KNOWN_FIELDS]


def attention_points(
    cfg: dict, namespace: Namespace, reqs: list[str] | None, containers: list[Container],
    previous: str | None, scan: ScanResult | None,
) -> list[str]:
    """What the reviewer should look at in this submission; empty when nothing stands out."""
    points = []
    compat = cfg["compatibility"]
    if namespace.new:
        points.append(
            f"New namespace `{cfg['namespace']}` claimed: `bricks/{cfg['namespace']}/{OWNERS_FILE}` is created "
            f"with @{cfg['author_handle']} as its only owner."
        )
    if namespace.renamed_from:
        points.append(
            f"The owner changed handle: `bricks/{cfg['namespace']}/{OWNERS_FILE}` records the account as "
            f"@{namespace.renamed_from}, today it is @{cfg['author_handle']} (same account id). "
            f"Update the handle in `{OWNERS_FILE}`."
        )
    groups = by_compose(containers)
    for compose, group in groups.items():
        published = [p for c in group for p in c.ports]
        host = sum(c.host_network for c in group)
        ports = ", ".join(md_code(p) for p in published) or "none"
        if host:
            ports += f"; {plural(host, 'container')} on the host network (`network_mode: host`)"
        # one compose file, the base one: no need to name it
        where = "" if list(groups) == [COMPOSE_FILE] else f" from {compose_label(compose)}"
        points.append(f"Runs {plural(len(group), 'container')}{where}; ports published by the containers: {ports}.")
    if "ports" in compat:
        points.append(f"Ports declared in `brick_config.yaml`: {format_field('ports', compat['ports'])}.")
    if reqs:
        points.append(f"Installs {plural(len(reqs), 'Python package')} from `requirements.txt`.")
    if previous and semver_key(cfg["version"]) < semver_key(previous):
        points.append(
            f"Version {cfg['version']} is older than the newest published one, {previous}: a release on a previous line."
        )
    for key in ("requires_services", "requires_display"):
        if key in compat:
            points.append(f"{FIELD_LABELS[key]}: {format_field(key, compat[key])}.")
    if scan is not None and scan.warning:
        points.append(f"Antimalware: {scan.note}.")
    unsupported = [k for k in UNSUPPORTED_FIELDS if k in cfg["rest"]]
    if unsupported:
        points.append(
            "Declares AI model attributes that App Lab does not support yet for the bricks of the registry: "
            + ", ".join(md_code(k) for k in unsupported)
            + ". Check that the brick works without them: with `model_by_boards`, an app using the brick does not start."
        )
    unknown = unknown_keys(cfg)
    if unknown:
        points.append(
            "`brick_config.yaml` keys the bot does not recognise: "
            + ", ".join(md_code(k) for k in unknown) + "."
        )
    return points


def plural(n: int, word: str) -> str:
    """`1 configuration variable`, `3 configuration variables`."""
    return f"{n} {word}{'' if n == 1 else 's'}"


def render_pr_summary(
    *, cfg: dict, namespace: Namespace, layout: ZipLayout, url: str, sha: str, size: int,
    scan: ScanResult | None, reqs: list[str] | None, containers: list[Container], previous: str | None,
    notes: str, submitter: str, issue: int, log_url: str | None = None, with_files: bool = True,
) -> str:
    """The pull request body above the footer, in this order: header line, attention box, Brick,
    Release (table, file list), Compatibility, Configuration variables, Python
    Dependencies, Containers, Notes from the author.

    Configuration variables and Python Dependencies appear only when the brick
    declares some; the other sections are always there, a value the submission
    does not declare written `_omitted_` or `_missing field_`. `reqs` is None
    when the brick has no requirements.txt. The file list is dropped (and the
    summary says so) when the summary would not fit the body size limit of
    GitHub, which counts collapsed sections too.
    """
    compat = cfg["compatibility"]
    rest = cfg["rest"]
    if not previous:
        newest = "new brick"
    elif semver_key(cfg["version"]) < semver_key(previous):
        newest = f"newest published: {previous}; this one is older, a release on a previous line"
    else:
        newest = f"newest published: {previous}"
    out = [f"Submitted by @{submitter} · issue #{issue} · {md_code(cfg['id'])} **{cfg['version']}** ({newest})", ""]

    points = attention_points(cfg, namespace, reqs, containers, previous, scan)
    if points:
        out += ["> [!IMPORTANT]", "> **To look at in this submission**", *(f"> - {p}" for p in points), ""]

    ns = cfg["namespace"]
    owners = (
        f"{md_code(ns)}, new: `bricks/{ns}/{OWNERS_FILE}` created with @{cfg['author_handle']}"
        if namespace.new
        else f"{md_code(ns)}, owners: " + ", ".join(f"@{o.handle}" for o in namespace.owners)
    )
    out += ["### Brick", ""] + md_table(["", ""], [
        ["ID", md_cell(md_code(cfg["id"]))],
        ["Version", md_cell(cfg["version"])],
        ["Name", md_cell(cfg["name"])],
        ["Description", md_cell(cfg["description"])],
        ["Author", md_cell(f"{cfg['author']} (@{cfg['author_handle']})")],
        ["Namespace", md_cell(owners)],
        ["Category", md_cell(cfg["category"] or OMITTED)],
        ["License", md_cell(f"{md_code(cfg['license'])} (OSI approved, as declared in `brick_config.yaml`)")],
        ["Repository", md_cell(cfg["brick_repo"])],
    ]) + [""]

    zip_name = urllib.parse.unquote(url.rsplit("/", 1)[-1]).replace("]", "\\]")
    layout_text = (f"tree inside {md_code(layout.prefix + '/')}" if layout.prefix else "tree at the zip root")
    out += ["### Release", ""] + md_table(["", ""], [
        ["Zip", md_cell(f"[{zip_name}]({url}) · {human_size(size)} · {len(layout.files)} files")],
        ["SHA-256", md_cell(f"`{sha}` ✅ verified")],
        ["Layout", md_cell(f"{layout_text} · module {md_code(layout.brick_rel + '/')}")],
        ["Docs", md_cell(f"`{layout.brick_rel}/README.md` · `{API_DOCS_FILE}`" + ("" if layout.has_api_docs else f": {OMITTED}"))],
        ["Examples", md_cell(", ".join(md_code(f"examples/{e}/") for e in layout.examples) or OMITTED)],
        ["Antimalware", md_cell(antimalware_text(scan, log_url))],
    ]) + [""]
    if with_files:
        listed = layout.files[:MAX_LISTED_FILES]
        more = len(layout.files) - len(listed)
        out += [f"<details><summary>Files in the zip ({len(layout.files)})</summary>", "", "```", *listed]
        out += ([f"… and {more} more"] if more else []) + ["```", "", "</details>", ""]
    else:
        out += [
            f"_Files in the zip ({len(layout.files)}): list dropped, "
            "the pull request body would exceed the size limit of GitHub._",
            "",
        ]

    # field names as written in brick_config.yaml
    # no supported_boards: arduino-app-cli offers the version on every board
    boards = (
        format_field("supported_boards", compat["supported_boards"])
        if "supported_boards" in compat
        else f"{MISSING_FIELD}: every board"
    )
    out += ["### Compatibility", ""] + md_table(["Field", "Value"], [
        [md_code("supported_boards"), md_cell(boards)],
        [md_code("min_app_cli"), md_cell(cfg["min_app_cli"] or MISSING_FIELD)],
    ]) + [""]

    variables = rest.get("variables") or []
    if variables:
        out += ["### Configuration variables", "", f"This brick contains {plural(len(variables), 'configuration variable')}.", ""]

    if reqs:
        out += ["### Python Dependencies", "", *(f"- {md_code(r)}" for r in reqs), ""]

    out += ["### Containers", ""]
    groups = by_compose(containers)
    for compose, group in groups.items():
        if list(groups) != [COMPOSE_FILE]:
            out += [f"**{compose_label(compose)}**", ""]
        out += md_table(["Service", "Image", "Tag", "Digest"], [
            [md_cell(md_code(c.service)), md_cell(md_code(c.repository)),
             md_cell(md_code(c.tag) if c.tag else OMITTED), md_cell(md_code(c.digest))]
            for c in group
        ]) + [""]
    if containers:
        many = list(groups) != [COMPOSE_FILE]
        out += [
            "<details><summary>Full image references</summary>", "",
            *(f"- {md_code(c.compose) + ' · ' if many else ''}{md_code(c.service)}: {md_code(c.image)}" for c in containers),
            "", "</details>", "",
        ]
    else:
        out += [f"{OMITTED} (no `brick_compose.yaml`)", ""]

    notes = notes.strip()
    if len(notes) > NOTES_MAX_CHARS:
        notes = notes[:NOTES_MAX_CHARS].rstrip() + f"… (shortened: the full text is in issue #{issue})"
    out += ["### Notes from the author", ""]
    out += [("> " + line) if line.strip() else ">" for line in notes.splitlines()] if notes else [OMITTED]

    text = "\n".join(out)
    if with_files and len(text) > MAX_SUMMARY_CHARS:
        return render_pr_summary(
            cfg=cfg, namespace=namespace, layout=layout, url=url, sha=sha, size=size, scan=scan, reqs=reqs,
            containers=containers, previous=previous, notes=notes, submitter=submitter, issue=issue, log_url=log_url,
            with_files=False,
        )
    return text


# ---------------------------------------------------------------- main ----


def set_outputs(values: dict[str, str]) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    stream = open(out, "a", encoding="utf-8") if out else sys.stdout
    with stream:
        for key, value in values.items():
            if "\n" in value:
                stream.write(f"{key}<<__EOF__\n{value}\n__EOF__\n")
            else:
                stream.write(f"{key}={value}\n")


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
    ap.add_argument(
        "--submitted-at",
        default=None,
        help="ISO 8601 UTC creation time of the issue (github.event.issue.created_at); defaults to now",
    )
    ap.add_argument(
        "--log-url",
        default=None,
        help="URL of the job log, linked from the Antimalware row of the pull request",
    )
    scanner = ap.add_mutually_exclusive_group(required=True)
    scanner.add_argument(
        "--clamscan-docker",
        metavar="IMAGE",
        help="ClamAV image (e.g. clamav/clamav:stable): clamscan runs in it through `docker run`, "
        "the zip is scanned before anything else is read",
    )
    scanner.add_argument("--clamscan", help="local clamscan executable (local tests)")
    scanner.add_argument("--no-scan", action="store_true", help="skip the antimalware scan (local tests only)")
    ap.add_argument("--clamav-db", default=None, help="with --clamscan: ClamAV database directory (clamscan --database)")
    ap.add_argument(
        "--freshclam",
        action="store_true",
        help="with --clamscan-docker: update the signatures in the container before scanning "
        "(on failure the image signatures are used, with a note in the summary)",
    )
    ap.add_argument(
        "--clamav-pull-dir",
        default=None,
        help="with --clamscan-docker: status directory of the background `docker pull` to wait for",
    )
    ap.add_argument("--clamav-pull-timeout", type=float, default=300.0, help="seconds to wait for the pull")
    args = ap.parse_args()
    submitted_at = args.submitted_at or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", submitted_at):
        raise SystemExit(f"--submitted-at must be ISO 8601 UTC (YYYY-MM-DDTHH:MM:SSZ), got {submitted_at!r}")

    root = Path(args.repo_root).resolve()
    body = Path(args.body_file).read_text(encoding="utf-8")
    scanner = Scanner(
        clamscan=args.clamscan,
        database=args.clamav_db,
        image=args.clamscan_docker,
        freshclam=args.freshclam,
        pull_dir=Path(args.clamav_pull_dir) if args.clamav_pull_dir else None,
        pull_timeout=args.clamav_pull_timeout,
    )

    try:
        fields = parse_form(body)
        url, sha = check_form(fields)
        with tempfile.TemporaryDirectory() as tmp:
            zip_path = Path(tmp) / "brick.zip"
            check_public_repository(url)
            size = download(url, zip_path)
            actual = sha256_of(zip_path)
            if actual != sha:
                raise SubmissionError(
                    f"SHA-256 mismatch: the form says `{sha}`, the downloaded zip is `{actual}`"
                )
            extract_dir = Path(tmp) / "extracted"
            extract_dir.mkdir()
            layout = inspect_zip(zip_path, extract_dir)
            scan = None if args.no_scan else scan_for_malware(scanner, zip_path, extract_dir)
            brick_dir = layout.brick_dir(extract_dir)
            cfg = read_config(brick_dir, layout.namespace, layout.brick_name, args.submitter)
            check_release(cfg, url)
            check_license(cfg, url)
            reqs = read_requirements(brick_dir)
            containers = [
                c for rel in layout.compose_files for c in read_compose(layout.root_dir(extract_dir) / rel, rel)
            ]
        namespace = check_namespace(root, cfg["namespace"], args.submitter, args.submitter_id)
        manifest_path = (
            root / "bricks" / cfg["namespace"] / cfg["brick_name"] / "manifest.yaml"
        )
        previous = write_manifest(manifest_path, cfg, url, sha, size, args.issue, submitted_at)
        written = [manifest_path]
        if namespace.new:
            claim_namespace(namespace, cfg)
            written.append(namespace.owners_path)
    except SubmissionError as e:
        set_outputs({"ok": "false", "reason": str(e)})
        print(f"submission rejected: {e}")
        return 0
    except BotError as e:
        set_outputs({"bot_error": str(e)})
        print(f"bot error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        # not foreseen, so not the author's fault: a failure of the bot, with the traceback in the log
        traceback.print_exc()
        set_outputs({"bot_error": f"unexpected {type(e).__name__}: {e}"})
        return 1

    notes = fields.get(FORM_NOTES, "").strip()
    summary = render_pr_summary(
        cfg=cfg, namespace=namespace, layout=layout, url=url, sha=sha, size=size, scan=scan, reqs=reqs,
        containers=containers, previous=previous, notes="" if notes == "_No response_" else notes,
        submitter=args.submitter, issue=args.issue, log_url=args.log_url,
    )

    set_outputs(
        {
            "ok": "true",
            "id": cfg["id"],
            "version": cfg["version"],
            "manifest": str(manifest_path.relative_to(root)),
            "files": " ".join(str(p.relative_to(root)) for p in written),
            "branch": f"submission/{args.issue}-{cfg['namespace']}-{cfg['brick_name']}-{cfg['version']}",
            "pr_title": f"{cfg['id']} {cfg['version']}",
            "summary": summary,
        }
    )
    print(f"manifest written: {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
