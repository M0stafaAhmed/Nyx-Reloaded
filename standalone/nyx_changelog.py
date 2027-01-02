"""Read published NYX notes without fetching application files or scheduling an update."""
from datetime import date
from functools import lru_cache
from http.client import HTTPException, HTTPSConnection
import re

from standalone.update_channel import UpdateError, exclusive, read, require, revision


MAX_BYTES = 512 * 1024
GROUPS = {"Added", "Changed", "Fixed", "Removed", "Before updating"}
INVALID = "NYX could not read the release notes for this version."


def parse_notes(text):
    """A small Markdown subset. Return plain text, never rendered HTML."""
    releases = []
    titles = set()
    group = None
    for line in text.splitlines():
        line = line.strip()
        if not line or (not releases and line.startswith("# ")):
            continue
        heading = re.fullmatch(r"## (\d{4}-\d{2}-\d{2}) — (.{1,120})", line)
        if heading:
            day, title = heading.groups()
            try:
                date.fromisoformat(day)
            except ValueError as exc:
                raise UpdateError(INVALID) from exc
            require((day, title) not in titles, INVALID)
            titles.add((day, title))
            releases.append(dict(date=day, title=title, groups=[]))
            group = None
        elif releases and line.startswith("### "):
            label = line[4:]
            groups = releases[-1]["groups"]
            require(label in GROUPS and all(g["label"] != label for g in groups), INVALID)
            group = dict(label=label, items=[])
            groups.append(group)
        elif group and line.startswith("- ") and len(line) <= 1002:
            group["items"].append(line[2:])
        else:
            raise UpdateError(INVALID)
    require(releases and all(r["groups"] and all(g["items"] for g in r["groups"])
                             for r in releases), INVALID)
    return releases


@lru_cache(maxsize=4)
def published_notes(target):
    # Only a public, immutable document. No tokens, profile data or redirects.
    path = f"/M0stafaAhmed/Nyx-Reloaded/{revision(target)}/CHANGELOG.md"
    connection = HTTPSConnection("raw.githubusercontent.com", timeout=10)
    try:
        connection.request("GET", path)
        with connection.getresponse() as response:
            if response.status == 404:
                return []
            require(response.status == 200, "Could not load release notes from GitHub. Try again.")
            body = response.read(MAX_BYTES + 1)
            require(len(body) <= MAX_BYTES, INVALID)
            return parse_notes(body.decode("utf-8-sig"))
    except (HTTPException, OSError, UnicodeError) as exc:
        raise UpdateError("Could not load release notes from GitHub. Try again.") from exc
    finally:
        connection.close()


def local_notes(channel, commit):
    if not channel.git("ls-tree", "--name-only", revision(commit), "--", "CHANGELOG.md"):
        return []
    spec = f"{commit}:CHANGELOG.md"
    require(int(channel.git("cat-file", "-s", spec)) <= MAX_BYTES, INVALID)
    return parse_notes(channel.git("show", spec).lstrip("\ufeff"))


def changelog(channel, current, target):
    """Only the installed, scheduled or last checked version can be reviewed."""
    revision(current)
    revision(target)
    with exclusive(channel.guard):
        require(channel.local() == current, "Installed version changed. Check for updates again.")
        pending = read(channel.pending)
        if target == current:
            return local_notes(channel, current)
        if pending:
            channel.check_job(pending)
            require(pending["target"] == target and pending["before"] == current,
                    "Scheduled version changed. Refresh the update status.")
            notes = local_notes(channel, target)
            if pending["rollback"]:
                return notes
        else:
            require(channel.cache and channel.cache[1] == target,
                    "Check for updates again before reviewing this version.")
            notes = None
        installed = local_notes(channel, current)

    # Keep network waits outside the update lock. Both revisions are immutable.
    if notes is None:
        notes = published_notes(target)
    known = {(r["date"], r["title"]) for r in installed}
    return [r for r in notes if (r["date"], r["title"]) not in known]
