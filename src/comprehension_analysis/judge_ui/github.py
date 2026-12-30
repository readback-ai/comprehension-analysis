"""The sessions Entire.io saved in a public GitHub repo (docs/judge-ui.md).

Entire (entire.io) keeps a coding session's log in the repo it was worked in, as a checkpoint.
Two of the ways it has kept them are read here:

- on the branch `entire/checkpoints/v1`, each checkpoint in a folder named by its ID, twelve
  hex characters: `<the first two>/<the rest>/`;
- since Entire 0.10, as a ref of its own, `refs/entire/checkpoints/<shard>/<ID>`, whose tree is
  the checkpoint. The ID is a 26-character ULID, which starts with when it was made.

Inside a checkpoint each session has a numbered folder holding its log, `full.jsonl`, and a
`metadata.json` that says which session it is. A session that went on over several checkpoints
is in each of them, as far as it had got. (Checked against a public repo on Dec 3, 2026, by
its refs and the names of the files in one checkpoint: no file of it was read.)

A third way is not read: between the two, Entire kept checkpoints in a store of two kinds of
ref, `refs/entire/checkpoints/v2/main` and `refs/entire/checkpoints/v2/full/<generation>`,
with each session's log under another name. A look says when a repo has it.

`look` asks a repo what it holds without reading any of it: git's list of its refs, and
GitHub's own record of the repo, for whether it is public and what its license is. `pull`
fetches the checkpoints asked for, a few at a time, and hands back their sessions' logs. Only
a public repo on github.com is asked, over HTTPS and without this machine's saved sign-ins,
so a private repo reads as not there.

This fetches what one named repo published. It is not a crawler, and what it brings in is
not study data: the list it goes on (own.py) says what that needs.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from comprehension_analysis.judge_ui.own import MOST_BYTES, TOO_LARGE, OwnError
from comprehension_analysis.judge_ui.pool import CHECKPOINT_ID

BRANCH = "refs/heads/entire/checkpoints/v1"
REFS = "refs/entire/checkpoints/"
MOST_CHECKPOINTS = 20  # in one pull
MOST_SESSIONS = 60  # and of their sessions
MOST_PULLED = 500 * 1024 * 1024  # and of their logs together, in bytes
# And of what one pull may bring down in all, as git packs it: a log's size is known only
# once it is here, so a log too large to keep still counts toward this.
MOST_FETCHED = 2 * MOST_PULLED
# How far back the checkpoints branch is read for its latest checkpoints, in commits.
BRANCH_DEPTH = 60
OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
NAME = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}$")
ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$", re.IGNORECASE)
SESSION_LOG = re.compile(r"^(?P<place>\d{1,4})/full\.jsonl$")
# Licenses that let a repo's content be passed on, by the SPDX name GitHub gives them. A repo
# with another license, or none, keeps its sessions on this machine.
PASSES_ON = frozenset(
    {
        "0BSD",
        "AGPL-3.0",
        "Apache-2.0",
        "Artistic-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "BSD-3-Clause-Clear",
        "BSL-1.0",
        "CC-BY-4.0",
        "CC-BY-SA-4.0",
        "CC0-1.0",
        "EPL-2.0",
        "EUPL-1.2",
        "GPL-2.0",
        "GPL-3.0",
        "ISC",
        "LGPL-2.1",
        "LGPL-3.0",
        "MIT",
        "MIT-0",
        "MPL-2.0",
        "NCSA",
        "PostgreSQL",
        "UPL-1.0",
        "Unlicense",
        "Zlib",
    }
)
UNKNOWN = "?"  # a license GitHub's record couldn't be asked for


class GitHubError(OwnError):
    """Why a repo couldn't be looked at or pulled from, in the page's words."""


def repo_name(text: str) -> str:
    """`owner/name` from what someone typed: that, or the repo's address on github.com."""
    words = text.strip()
    words = re.sub(r"^(?:https?://)?(?:www\.)?github\.com/", "", words, flags=re.IGNORECASE)
    parts = [part for part in words.split("/") if part]
    if len(parts) >= 2:
        owner, name = parts[0], parts[1].removesuffix(".git")
        if OWNER.match(owner) and NAME.match(name):
            return f"{owner}/{name}"
    raise GitHubError("name a repo as owner/name, or paste its address on github.com")


@dataclass(frozen=True)
class Repo:
    """What a look found: no content, only what the repo holds and on what terms."""

    name: str  # owner/name
    public: bool | None  # None: GitHub's record of it couldn't be read
    license: str  # by its SPDX name; empty for none; UNKNOWN when it couldn't be asked
    refs: tuple[tuple[str, str, str], ...] = ()  # checkpoints kept as refs: (ID, ref, commit)
    branch: str = ""  # the checkpoints branch's commit, where there is one
    unread: int = 0  # refs of Entire's store between the two, which isn't read

    @property
    def passes_on(self) -> bool:
        """Whether the license lets the repo's content be passed on."""
        return self.license in PASSES_ON

    @property
    def license_words(self) -> str:
        """The license, and what it means here, in a sentence."""
        if self.license == UNKNOWN:
            return (
                "GitHub's record of the repo couldn't be read just now, so its license isn't"
                " known: what is pulled stays on this machine."
            )
        if not self.license:
            return (
                "The repo has no license, so its content isn't anyone else's to pass on:"
                " what is pulled stays on this machine."
            )
        if self.passes_on:
            return f"License: {self.license}, which allows passing its content on."
        return (
            f"License: {self.license}, which isn't one known to allow passing its content"
            " on: what is pulled stays on this machine."
        )


@dataclass(frozen=True)
class Session:
    """One session's log, as a checkpoint holds it."""

    checkpoint: str
    place: str  # its folder in the checkpoint
    data: bytes
    commit: str  # the commit the checkpoint was read at: with the repo, its pin
    ref: str
    session_id: str = ""  # Entire's ID for it, from its metadata
    agent: str = ""  # what its metadata calls the agent
    content_hash: str = ""


@dataclass
class Pulled:
    """What a pull brought back, and what it left, by checkpoint."""

    sessions: list[Session] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def ulid_time(checkpoint: str) -> datetime | None:
    """When a ULID was made: its first ten characters count milliseconds."""
    if not ULID.match(checkpoint):
        return None
    digits = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    stamp = 0
    for letter in checkpoint[:10].upper():
        stamp = stamp * 32 + digits.index(letter)
    try:
        return datetime.fromtimestamp(stamp / 1000, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _record(name: str, api: str = "https://api.github.com/") -> dict | None:
    """GitHub's own record of a repo, or None when it couldn't be read: asked once, without
    a sign-in."""
    request = urllib.request.Request(
        f"{api}repos/{name}",
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "comprehension-analysis judge-ui",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            found = json.load(reply)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    return found if isinstance(found, dict) else None


class GitHub:
    """Public repos on github.com, asked with git and one unsigned question to GitHub."""

    def __init__(
        self,
        base: str = "https://github.com/",
        *,
        record: Callable[[str], dict | None] = _record,
        git: str = "git",
    ) -> None:
        self.base, self._record, self._git = base, record, git
        self._busy = threading.Lock()

    def _run(
        self, *args: str, cwd: Path | None = None, timeout: int = 120, check: bool = True
    ) -> subprocess.CompletedProcess:
        """Run git without this machine's saved sign-ins, over HTTPS only, and never asking
        at a prompt: a repo that needs a sign-in reads as not there."""
        allowed = "file" if self.base.startswith("file://") else "https"
        command = [
            self._git,
            "-c",
            "credential.helper=",
            "-c",
            "protocol.allow=never",
            "-c",
            f"protocol.{allowed}.allow=always",
            *args,
        ]
        environ = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true"}
        try:
            done = subprocess.run(
                command, cwd=cwd, capture_output=True, timeout=timeout, env=environ
            )
        except FileNotFoundError as error:
            raise GitHubError("git isn't installed on this machine") from error
        except subprocess.TimeoutExpired as error:
            raise GitHubError("GitHub didn't answer in time: try again") from error
        if check and done.returncode != 0:
            raise GitHubError("git couldn't read the repo: check its name, and the connection")
        return done

    def look(self, text: str) -> Repo:
        """What the repo named in `text` holds, without reading any of it."""
        name = repo_name(text)
        listed = self._run(
            "ls-remote", f"{self.base}{name}.git", f"{REFS}*", BRANCH, timeout=60, check=False
        )
        if listed.returncode != 0:
            raise GitHubError(
                "no public repo of that name answered on github.com: check the name. A"
                " private repo reads as not there"
            )
        refs, branch, unread = [], "", 0
        for line in listed.stdout.decode("utf-8", errors="replace").splitlines():
            commit, _, ref = line.partition("\t")
            if ref == BRANCH:
                branch = commit
            elif ref.startswith(f"{REFS}v2/"):
                unread += 1
            elif ref.startswith(REFS) and CHECKPOINT_ID.match(ref.rsplit("/", 1)[-1]):
                refs.append((ref.rsplit("/", 1)[-1], ref, commit))
        about = self._record(name)
        if about is None or "private" not in about:
            return Repo(name, None, UNKNOWN, tuple(refs), branch, unread)
        found = about.get("license")
        spdx = str(found.get("spdx_id") or "") if isinstance(found, dict) else ""
        return Repo(name, not about["private"], spdx, tuple(refs), branch, unread)

    def pull(self, repo: Repo, scratch: Path, ids: Sequence[str] = (), latest: int = 0) -> Pulled:
        """Fetch checkpoints of `repo` and hand back their sessions' logs: the ones named
        by `ids`, or the `latest` ones. What is fetched is kept in `scratch` only while this
        runs."""
        if max(len(ids), latest) > MOST_CHECKPOINTS:
            raise GitHubError(f"at most {MOST_CHECKPOINTS} checkpoints at a time")
        if not ids and latest < 1:
            raise GitHubError("say how many checkpoints to pull, or name them")
        if not repo.refs and not repo.branch:
            raise GitHubError(
                "this repo's checkpoints are in a store of Entire's that isn't read yet"
                if repo.unread
                else "Entire hasn't saved a checkpoint in this repo"
            )
        if not self._busy.acquire(blocking=False):  # one pull's scratch folder at a time
            raise GitHubError("a pull is in progress: wait for it to finish")
        store = scratch / "repo.git"
        try:
            shutil.rmtree(scratch, ignore_errors=True)
            scratch.mkdir(parents=True)
            self._run("init", "-q", "--bare", str(store))
            self._run("remote", "add", "origin", f"{self.base}{repo.name}.git", cwd=store)
            return self._pull(repo, store, list(dict.fromkeys(ids)), latest)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
            self._busy.release()

    def checkpoint_ids(self, repo: Repo, scratch: Path) -> list[str]:
        """Every checkpoint `repo` holds, by ID: the ones kept as refs, then the branch's. The
        branch's names are read without any file of it."""
        ids = [checkpoint for checkpoint, _, _ in repo.refs]
        if repo.branch:
            store = scratch / "repo.git"
            try:
                shutil.rmtree(scratch, ignore_errors=True)
                scratch.mkdir(parents=True)
                self._run("init", "-q", "--bare", str(store))
                self._run(
                    "fetch", "-q", "--depth", "1", "--no-tags", "--filter=blob:none",
                    f"{self.base}{repo.name}.git", f"+{BRANCH}:refs/pulled/v1",
                    cwd=store, timeout=300,
                )  # fmt: skip
                paths = self._paths(store, "refs/pulled/v1")
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
            ids += sorted({f"{path[:2]}{path[3:13]}" for path in paths if _on_branch(path)})
        return list(dict.fromkeys(ids))

    def _pull(self, repo: Repo, store: Path, ids: list[str], latest: int) -> Pulled:
        done = Pulled()
        by_id = {checkpoint.lower(): (ref, commit) for checkpoint, ref, commit in repo.refs}
        from_refs: list[str] = []  # checkpoints to read from a ref of their own
        from_branch: list[str] = []  # and from the checkpoints branch
        if ids:
            for place, text in enumerate(ids, 1):
                checkpoint = text.strip()
                if not CHECKPOINT_ID.match(checkpoint):
                    done.notes.append(f"Line {place}: not a checkpoint ID.")
                elif checkpoint.lower() in by_id:
                    from_refs.append(checkpoint.lower())
                elif repo.branch and not ULID.match(checkpoint):
                    from_branch.append(checkpoint.lower())
                else:
                    done.notes.append(f"Line {place}: the repo has no checkpoint of this ID.")
        else:
            dated = sorted((c for c in by_id if ULID.match(c)), reverse=True)
            from_refs = dated[:latest]
            if not repo.branch and len(from_refs) < latest:
                # Checkpoints moved from a branch that is gone keep their old IDs, which
                # say nothing of when they were made: some of them, then, not the latest.
                undated = [c for c in by_id if not ULID.match(c)][: latest - len(from_refs)]
                if undated:
                    done.notes.append(
                        f"{len(undated)} of the checkpoints pulled carry no date in their ID:"
                        " they are some of the repo's, not its latest."
                    )
                from_refs += undated
        if from_refs:
            specs = [f"+{by_id[c][0]}:refs/pulled/{c}" for c in from_refs]
            # Without the files' contents, as the branch is fetched: a checkpoint holds more
            # than session logs, and a log is fetched when it is read, within the limits.
            self._run(
                "fetch", "-q", "--depth", "1", "--no-tags", "--filter=blob:none",
                "origin", *specs, cwd=store, timeout=300,
            )  # fmt: skip
            for checkpoint in from_refs:
                ref, _ = by_id[checkpoint]
                named = ref.rsplit("/", 1)[-1]  # as the repo writes it
                revision = f"refs/pulled/{checkpoint}"
                paths = self._paths(store, revision)
                # The commit that was fetched: the ref may have moved since it was listed.
                commit = self._commit(store, revision)
                self._read(store, revision, "", paths, named, ref, commit, done)
        short = latest - len(from_refs) if not ids else 0
        if repo.branch and (from_branch or short > 0):
            deep = "1" if ids else str(BRANCH_DEPTH)
            self._run(
                "fetch", "-q", "--depth", deep, "--no-tags", "--filter=blob:none",
                "origin", f"+{BRANCH}:refs/pulled/v1", cwd=store, timeout=300,
            )  # fmt: skip
            paths = self._paths(store, "refs/pulled/v1")
            tip = self._commit(store, "refs/pulled/v1")  # as fetched, wherever it was before
            held = {f"{path[:2]}{path[3:13]}" for path in paths if _on_branch(path)}
            if not ids:
                from_branch = [c for c in self._latest(store) if c in held][:short]
            for checkpoint in from_branch:
                if checkpoint not in held:
                    done.notes.append(f"Checkpoint {checkpoint}: not in the repo.")
                    continue
                under = f"{checkpoint[:2]}/{checkpoint[2:]}/"
                self._read(store, "refs/pulled/v1", under, paths, checkpoint, BRANCH, tip, done)
        found = len(from_refs) + len(from_branch)
        if not ids and found < latest:
            done.notes.append(
                f"{found} of the {latest} checkpoints asked for were there to pull, as far"
                " back as the repo was read."
            )
        _keep_the_fullest(done)
        return done

    def _commit(self, store: Path, revision: str) -> str:
        """The commit a fetched revision is at. A session is pinned to this, the commit it
        was read at, and not to what the repo's refs said when they were listed."""
        found = self._run("rev-parse", "--verify", f"{revision}^{{commit}}", cwd=store)
        return found.stdout.decode("ascii", errors="replace").strip()

    def _paths(self, store: Path, revision: str) -> list[str]:
        """Every file's path in a revision's tree. Reading the tree fetches no file."""
        listed = self._run("ls-tree", "-r", "--name-only", "-z", revision, cwd=store)
        return [
            path for path in listed.stdout.decode("utf-8", errors="replace").split("\0") if path
        ]

    def _latest(self, store: Path) -> list[str]:
        """The checkpoints the branch's latest commits wrote, the latest first. The commit
        the fetched history starts at is left out: it would name every checkpoint there is."""
        shallow = store / "shallow"
        starts = set(shallow.read_text().split()) if shallow.exists() else set()
        log = self._run(
            "log", "--no-renames", "--name-only", "-z", "--format=%x01%H", "refs/pulled/v1",
            cwd=store,
        )  # fmt: skip
        found: dict[str, None] = {}
        for commit in log.stdout.decode("utf-8", errors="replace").split("\x01"):
            sha, _, names = commit.partition("\0")
            if sha.strip() in starts:
                continue
            for path in names.split("\0"):
                path = path.strip()
                if _on_branch(path):
                    found.setdefault(f"{path[:2]}{path[3:13]}", None)
        return list(found)

    def _blob(self, store: Path, revision: str, path: str) -> bytes | None:
        """A file of a revision, fetched if it isn't here yet; None when it is too large."""
        size = self._run("cat-file", "-s", f"{revision}:{path}", cwd=store, timeout=300)
        if int(size.stdout.strip() or 0) > MOST_BYTES:
            return None
        return self._run("cat-file", "blob", f"{revision}:{path}", cwd=store, timeout=300).stdout

    def _read(
        self,
        store: Path,
        revision: str,
        under: str,
        tree: Sequence[str],
        checkpoint: str,
        ref: str,
        commit: str,
        done: Pulled,
    ) -> None:
        """Read each session's log from the checkpoint at `under` in `revision`'s `tree`."""
        paths = {path[len(under) :] for path in tree if path.startswith(under)}
        logs = sorted(
            (found["place"] for path in paths if (found := SESSION_LOG.match(path))), key=int
        )
        if not logs:
            done.notes.append(f"Checkpoint {checkpoint}: it holds no session's log.")
        for place in logs:
            what = f"Checkpoint {checkpoint}, session {place}"
            full = len(done.sessions) >= MOST_SESSIONS
            held = sum(len(session.data) for session in done.sessions)
            if full or held >= MOST_PULLED or _on_disk(store) >= MOST_FETCHED:
                done.notes.append(f"{what}: left for another pull, this one is full.")
                continue
            if any(path.startswith(f"{place}/full.jsonl.") for path in paths):
                # A log in several files would be read short: better not read than cut off.
                done.notes.append(f"{what}: left out, its log is split over several files.")
                continue
            data = self._blob(store, revision, f"{under}{place}/full.jsonl")
            if data is None:
                done.notes.append(f"{what}: {TOO_LARGE}.")
                continue
            about: dict = {}
            if f"{place}/metadata.json" in paths:
                try:
                    read = json.loads(self._blob(store, revision, f"{under}{place}/metadata.json"))
                    about = read if isinstance(read, dict) else {}
                except (TypeError, ValueError):
                    about = {}
            content_hash = ""
            if f"{place}/content_hash.txt" in paths:
                kept = self._blob(store, revision, f"{under}{place}/content_hash.txt") or b""
                content_hash = kept.decode("utf-8", errors="replace").strip()[:200]
            done.sessions.append(
                Session(
                    checkpoint=checkpoint,
                    place=place,
                    data=data,
                    commit=commit,
                    ref=ref,
                    session_id=str(about.get("session_id") or "")[:200],
                    agent=str(about.get("agent") or "")[:80],
                    content_hash=content_hash,
                )
            )


def _on_disk(store: Path) -> int:
    """How much a pull has brought down so far: the bytes of what git keeps of it."""
    total = 0
    for path in (store / "objects").rglob("*"):
        try:
            total += path.stat().st_size if path.is_file() else 0
        except OSError:
            continue
    return total


def _on_branch(path: str) -> bool:
    """Whether a path on the checkpoints branch is inside a checkpoint's folder."""
    return bool(re.match(r"^[0-9a-f]{2}/[0-9a-f]{10}/", path))


def _keep_the_fullest(done: Pulled) -> None:
    """A session that went on over several checkpoints is in each: keep the one that holds
    the most of it."""
    best: dict[str, Session] = {}
    for session in done.sessions:
        key = session.session_id or f"{session.checkpoint}/{session.place}"
        if key not in best or len(session.data) > len(best[key].data):
            best[key] = session
    dropped = len(done.sessions) - len(best)
    if dropped:
        done.notes.append(
            f"{dropped} earlier {'copy' if dropped == 1 else 'copies'} of the same sessions"
            " left out: another checkpoint holds more of each."
        )
    done.sessions = [session for session in done.sessions if session in best.values()]
