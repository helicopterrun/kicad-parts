"""gitinfo — git sync state for a board repo, surfaced in the cockpit header.

`status()` is network-free and fast (reads local refs only), so it's cheap to call on every
board switch: it reports the human version (`git describe`), the current commit, whether the
tree is dirty, and ahead/behind counts against the tracked upstream *as of the last fetch*.
`refresh()` does a `git fetch` first so "behind" reflects the real remote; `pull()` fast-
forwards. All three shell out to `git` with fixed argument lists (no shell) and time out, so
a wedged network or a non-repo board can never hang the dashboard.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

_LOCAL_TIMEOUT = 5
_NET_TIMEOUT = 40


def _git(root: Path, *args: str, timeout: int = _LOCAL_TIMEOUT,
         strip: bool = True) -> tuple[bool, str, str]:
    """Run `git <args>` in `root`. Returns (ok, stdout, stderr). stdout is stripped unless
    `strip=False` — column-sensitive output (porcelain) must keep its leading spaces."""
    try:
        p = subprocess.run(["git", *args], cwd=str(root), capture_output=True,
                            text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "", str(e)
    return p.returncode == 0, (p.stdout.strip() if strip else p.stdout), p.stderr.strip()


def _is_repo(root: Path) -> bool:
    ok, out, _ = _git(root, "rev-parse", "--is-inside-work-tree")
    return ok and out == "true"


def status(root: Path) -> dict:
    """Local-only sync snapshot (no network). `behind` is relative to the last fetch."""
    if not _is_repo(root):
        return {"is_repo": False}

    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")[1]
    version = _git(root, "describe", "--tags", "--always", "--dirty")[1]
    commit = _git(root, "rev-parse", "--short", "HEAD")[1]

    subject = date = ""
    ok, out, _ = _git(root, "log", "-1", "--format=%s%x00%cI")
    if ok and "\x00" in out:
        subject, date = out.split("\x00", 1)

    dirty_lines = _git(root, "status", "--porcelain", "--untracked-files=all", strip=False)[1]
    entries = [ln for ln in dirty_lines.splitlines() if ln.strip()]
    dirty_count = len(entries)
    # first ~40 changed paths, so the header can prefill a commit message + show what's staged
    changed = [{"code": ln[:2].strip(), "path": ln[3:].split(" -> ")[-1]} for ln in entries[:40]]

    upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    up = upstream[1] if upstream[0] else ""
    ahead = behind = 0
    if up:
        ok, out, _ = _git(root, "rev-list", "--left-right", "--count", "@{upstream}...HEAD")
        if ok and "\t" in out:
            b, a = out.split("\t", 1)
            behind, ahead = int(b or 0), int(a or 0)

    remote_url = _git(root, "remote", "get-url", "origin")[1]

    return {
        "is_repo": True, "branch": branch, "detached": branch == "HEAD",
        "version": version, "commit": commit, "subject": subject, "date": date,
        "dirty": dirty_count > 0, "dirty_count": dirty_count, "changed": changed,
        "upstream": up, "ahead": ahead, "behind": behind, "remote_url": remote_url,
        "synced": bool(up) and dirty_count == 0 and ahead == 0 and behind == 0,
    }


def refresh(root: Path) -> dict:
    """`git fetch` (network) so `behind` reflects the real remote, then re-report status."""
    if not _is_repo(root):
        return {"is_repo": False}
    ok, _, err = _git(root, "fetch", "--quiet", timeout=_NET_TIMEOUT)
    s = status(root)
    s["fetched"] = ok
    if not ok:
        s["error"] = err or "git fetch failed"
    return s


def _default_branch(root: Path) -> str:
    """The remote's default branch (usually `main`), from origin/HEAD. Falls back to `main`
    if origin/HEAD isn't set locally (never fetched, or a bare clone)."""
    ok, out, _ = _git(root, "rev-parse", "--abbrev-ref", "origin/HEAD")
    if ok and "/" in out:
        return out.split("/", 1)[1]
    return "main"


def sync_main(root: Path) -> dict:
    """Fast-forward the local default branch (`main`) from origin *without checking it out*,
    via `git fetch origin main:main`. Unlike `pull()`, this works while you're on a dirty
    feature branch — it only moves a ref, never touches the working tree. If `main` IS the
    current branch the refspec form is refused by git, so fall back to a normal ff-only pull.
    Returns status plus {synced_main, main_branch, main_commits, error}."""
    if not _is_repo(root):
        return {"is_repo": False, "synced_main": False, "error": "not a git repo"}
    br = _default_branch(root)
    if _git(root, "rev-parse", "--abbrev-ref", "HEAD")[1] == br:
        s = pull(root)                       # on main already → ordinary ff-only pull
        s["synced_main"] = s.get("pulled", False)
        s["main_branch"] = br
        s["main_commits"] = s.get("changed_commits", 0)
        return s
    before = _git(root, "rev-parse", br)[1]   # "" if the local branch doesn't exist yet
    ok, _, err = _git(root, "fetch", "origin", f"{br}:{br}", timeout=_NET_TIMEOUT)
    after = _git(root, "rev-parse", br)[1]
    s = status(root)
    s["synced_main"] = ok
    s["main_branch"] = br
    if ok:
        cnt = _git(root, "rev-list", "--count", f"{before}..{after}")[1] if before and before != after else "0"
        s["main_commits"] = int(cnt or 0)
    else:
        s["error"] = err or f"git fetch origin {br}:{br} failed (diverged or auth)"
    return s


def commit(root: Path, message: str) -> dict:
    """Stage everything (`git add -A`) and commit the working tree with `message` — for
    saving dashboard-side edits (`.cockpit/` sourcing/alternates/notes, House-lib symbols)
    from the cockpit itself. Local only; pushing stays a separate step. Returns status plus
    {committed, error}. Refuses an empty message or an empty (nothing-staged) tree."""
    if not _is_repo(root):
        return {"is_repo": False, "committed": False, "error": "not a git repo"}
    msg = (message or "").strip()
    if not msg:
        return {**status(root), "committed": False, "error": "empty commit message"}
    ok, _, err = _git(root, "add", "-A")
    if not ok:
        return {**status(root), "committed": False, "error": err or "git add failed"}
    if not _git(root, "diff", "--cached", "--name-only")[1]:
        return {**status(root), "committed": False, "error": "nothing to commit"}
    ok, _, err = _git(root, "commit", "-m", msg)   # argv list — no shell, message can't inject
    s = status(root)
    s["committed"] = ok
    if not ok:
        s["error"] = err or "git commit failed (is git user.name/email configured?)"
    return s


def push(root: Path) -> dict:
    """Push the current branch to its upstream (network). Returns status + {pushed, error}.
    Surfaces git's own error (no upstream, rejected non-ff, auth) instead of forcing."""
    if not _is_repo(root):
        return {"is_repo": False, "pushed": False, "error": "not a git repo"}
    ok, _, err = _git(root, "push", "--quiet", timeout=_NET_TIMEOUT)
    s = status(root)
    s["pushed"] = ok
    if not ok:
        s["error"] = err or "git push failed (no upstream, rejected, or auth)"
    return s


def pull(root: Path) -> dict:
    """Fast-forward pull (network). Refuses a non-ff or dirty tree rather than merging.
    Returns status plus {pulled, changed_commits, error}."""
    if not _is_repo(root):
        return {"is_repo": False, "pulled": False, "error": "not a git repo"}
    before = _git(root, "rev-parse", "HEAD")[1]
    ok, _, err = _git(root, "pull", "--ff-only", "--quiet", timeout=_NET_TIMEOUT)
    s = status(root)
    after = _git(root, "rev-parse", "HEAD")[1]
    s["pulled"] = ok
    if ok:
        cnt = _git(root, "rev-list", "--count", f"{before}..{after}")[1] if before != after else "0"
        s["changed_commits"] = int(cnt or 0)
    else:
        s["error"] = err or "git pull failed (diverged, dirty tree, or no upstream)"
    return s
