"""Run an application's own tests against this working tree's runtime, and say what happened.

``check`` runs the tests in the application's checkout with this tree's ``src`` first on the path, and returns a
report: the runtime the application imported, pytest's counts, the skips, the entries of the checkout that differ
after the run, and the problems that make the check fail.

It does not make the checkout read-only. The tests are the application's, run as they are, and they can write
wherever the user can. The check asks Python not to write bytecode and pytest not to write its cache, and compares a
snapshot of the checkout before and after (``snapshot``), so that a write is reported; it cannot prevent one, and
the snapshot has limits, which ``snapshot`` states. It runs no git command: ``git status`` can rewrite a repository's
index, and it says nothing of an edit to a file that already differs or is ignored.
"""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

GRAPH_SRC = Path(__file__).resolve().parents[2] / "src"

PROBE = "import json, graph_runtime as g; print(json.dumps([g.__file__, g.__version__, g.CONTRACT]))"
COUNTED = r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed)"
LISTED = 40                                       # how many differing entries a problem names


def snapshot(root: Path) -> dict[str, tuple]:
    """Every entry under ``root``, by its path relative to it: a file with its size and modification time, a symbolic
    link with its target (not followed), a directory (its name ends in ``/``), and what could not be read as
    ``unreadable``. Version-control directories, ignored files and files that already differ from a commit are
    entries like any other.

    What comparing two snapshots cannot show: a file rewritten to the same size with its modification time put
    back; an entry made and removed between the two; anything written outside ``root``; and who made a change, the
    tests or someone else at work in the checkout."""
    root = Path(root)
    seen: dict[str, tuple] = {}
    stack = [str(root)]
    while stack:
        here = stack.pop()
        name = "" if here == str(root) else os.path.relpath(here, root) + "/"
        try:
            entries = list(os.scandir(here))
        except OSError as exc:
            seen[name or "./"] = ("unreadable", type(exc).__name__)
            continue
        for entry in entries:
            rel = name + entry.name
            try:
                st = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(st.st_mode):
                    seen[rel] = ("link", os.readlink(entry.path))
                elif stat.S_ISDIR(st.st_mode):
                    seen[rel + "/"] = ("directory",)
                    stack.append(entry.path)
                else:
                    seen[rel] = ("file", st.st_size, st.st_mtime_ns)
            except OSError as exc:
                seen[rel] = ("unreadable", type(exc).__name__)
    return seen


def differences(before: dict[str, tuple], after: dict[str, tuple]) -> list[str]:
    """The entries that two snapshots do not share, in order: ``added``, ``removed`` or ``changed``, and the path."""
    out = []
    for rel in sorted(before.keys() | after.keys()):
        if rel not in before:
            out.append(f"added {rel}")
        elif rel not in after:
            out.append(f"removed {rel}")
        elif before[rel] != after[rel]:
            out.append(f"changed {rel}")
    return out


def summary_counts(summary: str) -> dict[str, int]:
    """pytest's last line as counts: '12 passed, 1 skipped in 0.5s' is {'passed': 12, 'skipped': 1}."""
    return {"error" if word.startswith("error") else word: int(n) for n, word in re.findall(COUNTED, summary)}


def check(repo: Path, tests: list[str], path: list[str] | None = None, max_skipped: int = 0,
          graph_src: Path = GRAPH_SRC) -> dict:
    """Run ``tests`` (as pytest takes them) from the checkout ``repo`` with this interpreter and ``graph_src`` first
    on the path, then the directories ``path``. The report's ``problems`` are (kind, text) pairs, the kinds being
    ``runtime`` (the application did not import this working tree), ``tests`` (a failure, an error, nothing run, or
    more skips than ``max_skipped``) and ``checkout`` (entries differ after the run); it is empty when the check
    passes."""
    repo, graph_src = Path(repo).resolve(), Path(graph_src).resolve()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH=os.pathsep.join([str(graph_src), *(path or [])]))

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, *args], cwd=repo, env=env, capture_output=True, text=True)

    report: dict = {"runtime": None, "version": None, "contract": None, "summary": "", "counts": {}, "skipped": [],
                    "differences": [], "problems": []}
    problems = report["problems"]
    before = snapshot(repo)

    probe = run("-c", PROBE)
    if probe.returncode != 0:
        problems.append(("runtime", "graph_runtime does not import in the checkout:\n" + probe.stderr[-2000:]))
    else:
        report["runtime"], report["version"], report["contract"] = json.loads(probe.stdout.strip().splitlines()[-1])
        if not Path(report["runtime"]).resolve().is_relative_to(graph_src):
            problems.append(("runtime", f"the application imported {report['runtime']}, not {graph_src}"))

    done = run("-m", "pytest", *tests, "-p", "no:cacheprovider", "-q", "-rs")
    lines = done.stdout.strip().splitlines()
    report["summary"] = summary = lines[-1] if lines else ""
    report["counts"] = counts = summary_counts(summary)
    report["skipped"] = [line for line in lines if line.startswith("SKIPPED")]
    if done.returncode != 0:
        problems.append(("tests", f"pytest ended with {done.returncode}:\n" + done.stdout[-4000:] +
                         done.stderr[-2000:]))
    elif not counts.get("passed") or set(counts) - {"passed", "skipped", "xfailed"}:
        problems.append(("tests", f"not a pass: {summary!r}"))
    if counts.get("skipped", 0) > max_skipped:
        problems.append(("tests", f"{counts['skipped']} skipped, {max_skipped} allowed:\n" +
                         "\n".join(report["skipped"] or [summary])))

    report["differences"] = changed = differences(before, snapshot(repo))
    if changed:
        more = [f"... and {len(changed) - LISTED} more"] if len(changed) > LISTED else []
        problems.append(("checkout", f"{len(changed)} entries of the checkout differ after the run (written by the "
                                     "tests, or by anything else at work in it):\n" +
                         "\n".join(changed[:LISTED] + more)))
    return report
