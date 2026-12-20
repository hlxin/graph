"""The consumer check (integrations/consumer) on synthetic checkouts made in a temporary directory: what it reports,
and what it cannot. No application's checkout is read."""

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import graph_runtime

HERE = Path(__file__).resolve().parents[1] / "integrations" / "consumer"
spec = importlib.util.spec_from_file_location("consumer_check", HERE / "consumer_check.py")
consumer_check = importlib.util.module_from_spec(spec)
sys.modules["consumer_check"] = consumer_check
spec.loader.exec_module(consumer_check)
snapshot, differences, check = consumer_check.snapshot, consumer_check.differences, consumer_check.check

PASSES = "import graph_runtime\n\ndef test_it():\n    assert graph_runtime.CONTRACT\n"


def checkout(root: Path, test: str = PASSES, **files: str) -> Path:
    """A synthetic application checkout: its own pytest configuration, one test file, and the files given."""
    repo = root / "application"
    (repo / "tests").mkdir(parents=True)
    (repo / "pytest.ini").write_text("[pytest]\n")
    (repo / "tests" / "test_adapter.py").write_text(test)
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    return repo


def kinds(report: dict) -> list[str]:
    return [kind for kind, _ in report["problems"]]


def text(report: dict, kind: str) -> str:
    return "\n".join(t for k, t in report["problems"] if k == kind)


# --- the snapshot: what it shows -----------------------------------------------------------------------------------

def test_a_snapshot_shows_added_removed_and_changed_entries(tmp_path):
    (tmp_path / "kept").write_text("same")
    (tmp_path / "grows").write_text("1")
    (tmp_path / "goes").write_text("x")
    (tmp_path / "deep" / "er").mkdir(parents=True)
    (tmp_path / "deep" / "er" / "inner").write_text("1")
    os.symlink("kept", tmp_path / "link")
    before = snapshot(tmp_path)
    assert before["deep/er/"] == ("directory",) and before["link"] == ("link", "kept")
    assert before["kept"][:2] == ("file", 4)
    assert differences(before, snapshot(tmp_path)) == []

    (tmp_path / "grows").write_text("12")
    (tmp_path / "goes").unlink()
    (tmp_path / "deep" / "er" / "inner").write_text("22")
    (tmp_path / "new").mkdir()
    (tmp_path / "link").unlink()
    os.symlink("grows", tmp_path / "link")
    assert differences(before, snapshot(tmp_path)) == [
        "changed deep/er/inner", "removed goes", "changed grows", "changed link", "added new/"]


def test_a_rewrite_of_the_same_size_shows_by_its_modification_time(tmp_path):
    f = tmp_path / "record"
    f.write_text("aaaa")
    os.utime(f, ns=(10 ** 18, 10 ** 18))
    before = snapshot(tmp_path)
    f.write_text("bbbb")
    os.utime(f, ns=(10 ** 18 + 1, 10 ** 18 + 1))
    assert differences(before, snapshot(tmp_path)) == ["changed record"]


def test_an_edit_git_status_does_not_show_is_in_the_snapshot(tmp_path):
    """A tracked file that already differs from its commit, and an ignored file, are edited: ``git status`` prints
    the same lines before and after (the reason the check does not rely on it), and the snapshot names both."""
    if shutil.which("git") is None:
        pytest.skip("needs git, to show what its status leaves out")
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_OPTIONAL_LOCKS="0")

    def git(*args):
        done = subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                               *args], env=env, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout

    git("init", "-q")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "tracked.txt").write_text("committed\n")
    git("add", ".gitignore", "tracked.txt")
    git("commit", "-q", "-m", "first")
    (tmp_path / "tracked.txt").write_text("already edited\n")
    (tmp_path / "ignored.txt").write_text("one\n")
    status, before = git("status", "--porcelain", "--ignored"), snapshot(tmp_path)
    assert status.splitlines() == [" M tracked.txt", "!! ignored.txt"]

    (tmp_path / "tracked.txt").write_text("edited again, differently\n")
    (tmp_path / "ignored.txt").write_text("two, and longer\n")
    assert git("status", "--porcelain", "--ignored") == status
    assert differences(before, snapshot(tmp_path)) == ["changed ignored.txt", "changed tracked.txt"]


def test_an_unreadable_directory_is_an_entry_not_an_error(tmp_path):
    closed = tmp_path / "closed"
    closed.mkdir()
    (closed / "inside").write_text("x")
    closed.chmod(0)
    try:
        if os.access(closed, os.R_OK):
            pytest.skip("this user reads a directory without permissions")
        seen = snapshot(tmp_path)
    finally:
        closed.chmod(0o700)
    assert seen["closed/"] == ("unreadable", "PermissionError") and "closed/inside" not in seen
    assert differences(seen, snapshot(tmp_path)) == ["changed closed/", "added closed/inside"]


# --- the snapshot: what it cannot show -----------------------------------------------------------------------------

def test_limit_a_rewrite_of_the_same_size_with_its_time_put_back_is_not_seen(tmp_path):
    f = tmp_path / "record"
    f.write_text("aaaa")
    before, was = snapshot(tmp_path), f.stat()
    f.write_text("bbbb")
    os.utime(f, ns=(was.st_atime_ns, was.st_mtime_ns))
    assert f.read_text() == "bbbb" and differences(before, snapshot(tmp_path)) == []


def test_limit_an_entry_made_and_removed_between_the_snapshots_is_not_seen(tmp_path):
    (tmp_path / "kept").write_text("x")
    before = snapshot(tmp_path)
    (tmp_path / "scratch").write_text("written, then removed")
    (tmp_path / "scratch").unlink()
    assert differences(before, snapshot(tmp_path)) == []


def test_limit_a_write_outside_the_checkout_is_not_seen(tmp_path):
    repo = tmp_path / "checkout"
    repo.mkdir()
    before = snapshot(repo)
    (tmp_path / "beside").write_text("outside the checkout")
    assert differences(before, snapshot(repo)) == []


# --- the check, on a synthetic application ------------------------------------------------------------------------

def test_a_clean_run_passes_and_names_this_runtime(tmp_path):
    report = check(checkout(tmp_path), ["tests"])
    assert report["problems"] == [] and report["differences"] == []
    assert report["counts"] == {"passed": 1}
    assert Path(report["runtime"]).resolve() == Path(graph_runtime.__file__).resolve()
    assert (report["version"], report["contract"]) == (graph_runtime.__version__, graph_runtime.CONTRACT)


def test_the_check_needs_no_git(tmp_path, monkeypatch):
    """The checkout is no repository and no ``git`` is on the path: the check runs the same, and still reports a
    write."""
    empty = tmp_path / "no-programs"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    assert shutil.which("git") is None
    assert check(checkout(tmp_path), ["tests"])["problems"] == []
    writes = "from pathlib import Path\n\ndef test_it():\n    Path('made-by-a-test').write_text('x')\n"
    report = check(checkout(tmp_path / "second", writes), ["tests"])
    assert kinds(report) == ["checkout"] and report["differences"] == ["added made-by-a-test"]


def test_a_test_that_writes_into_the_checkout_is_reported_not_prevented(tmp_path):
    """The application's test adds a file, rewrites one and removes one. The tests pass; the check does not, and
    names the three. The writes happened: the check reports, it does not undo."""
    writes = ("from pathlib import Path\n\ndef test_it():\n    Path('output.json').write_text('{}')\n"
              "    Path('data/records.txt').write_text('rewritten, longer')\n    Path('data/old.txt').unlink()\n")
    repo = checkout(tmp_path, writes, **{"data/records.txt": "as committed", "data/old.txt": "x"})
    report = check(repo, ["tests"])
    assert report["counts"] == {"passed": 1} and kinds(report) == ["checkout"]
    assert report["differences"] == ["removed data/old.txt", "changed data/records.txt", "added output.json"]
    assert "3 entries of the checkout differ" in text(report, "checkout")
    assert (repo / "output.json").exists() and (repo / "data" / "records.txt").read_text() == "rewritten, longer"


def test_limit_a_test_that_writes_outside_the_checkout_passes_the_check(tmp_path):
    outside = tmp_path / "outside.txt"
    writes = f"from pathlib import Path\n\ndef test_it():\n    Path({str(outside)!r}).write_text('x')\n"
    report = check(checkout(tmp_path, writes), ["tests"])
    assert report["problems"] == [] and outside.read_text() == "x"


def test_a_failure_an_error_and_no_tests_are_problems(tmp_path):
    failing = check(checkout(tmp_path / "a", "def test_it():\n    assert False\n"), ["tests"])
    assert kinds(failing) == ["tests"] and failing["counts"] == {"failed": 1}
    broken = check(checkout(tmp_path / "b", "import a_module_that_does_not_exist\n"), ["tests"])
    assert kinds(broken) == ["tests"] and broken["counts"] == {"error": 1}
    missing = check(checkout(tmp_path / "c"), ["tests/test_not_there.py"])
    assert kinds(missing) == ["tests"] and missing["counts"] == {}
    empty = check(checkout(tmp_path / "d", "X = 1\n"), ["tests"])
    assert kinds(empty) == ["tests"] and empty["counts"] == {}


def test_a_skip_is_a_problem_unless_it_is_allowed(tmp_path):
    skips = ("import pytest\n\ndef test_runs():\n    pass\n\n"
             "def test_skips():\n    pytest.skip('needs something that is not here')\n")
    repo = checkout(tmp_path, skips)
    strict = check(repo, ["tests"])
    assert kinds(strict) == ["tests"] and strict["counts"] == {"passed": 1, "skipped": 1}
    assert "needs something that is not here" in text(strict, "tests")
    assert check(repo, ["tests"], max_skipped=1)["problems"] == []
    only_skips = check(checkout(tmp_path / "b", "import pytest\npytest.skip('all of it', allow_module_level=True)\n"),
                       ["tests"], max_skipped=5)
    assert kinds(only_skips) == ["tests"]                    # nothing passed: allowed skips are still not a pass


def test_the_applications_own_copy_of_the_runtime_does_not_stand_in_for_this_one(tmp_path):
    """The checkout carries a package named ``graph_runtime`` on its own path. This working tree's comes first, so
    the tests run on it; when it is not the one imported, that is a ``runtime`` problem."""
    stale = "__version__ = '0.0.0'\nCONTRACT = 'stale'\n"
    repo = checkout(tmp_path, **{"src/graph_runtime/__init__.py": stale})
    report = check(repo, ["tests"], path=[str(repo / "src")])
    assert report["problems"] == [] and report["version"] == graph_runtime.__version__

    elsewhere = tmp_path / "another-tree"
    (elsewhere / "graph_runtime").mkdir(parents=True)
    (elsewhere / "graph_runtime" / "__init__.py").write_text(stale)
    report = check(repo, ["tests"], graph_src=tmp_path / "not-a-tree", path=[str(elsewhere)])
    assert "runtime" in kinds(report) and report["version"] == "0.0.0"


def test_the_check_as_run_from_the_environment(tmp_path):
    """``pytest integrations/consumer`` with the two variables naming a synthetic checkout: it passes on a clean
    one, fails on one whose test writes into it and names the file, and skips without the variables."""
    writes = "from pathlib import Path\n\ndef test_it():\n    Path('made-by-a-test').write_text('x')\n"
    clean, dirty = checkout(tmp_path / "a"), checkout(tmp_path / "b", writes)

    def run(**named):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GRAPH_CONSUMER_")}
        done = subprocess.run([sys.executable, "-m", "pytest", str(HERE), "-p", "no:cacheprovider", "-q", "-rs"],
                              cwd=HERE.parents[1], env=dict(env, PYTHONDONTWRITEBYTECODE="1", **named),
                              capture_output=True, text=True)
        return done.returncode, consumer_check.summary_counts(done.stdout.strip().splitlines()[-1]), done.stdout

    assert run(GRAPH_CONSUMER_REPO=str(clean), GRAPH_CONSUMER_TESTS="tests")[:2] == (0, {"passed": 3})
    code, counts, out = run(GRAPH_CONSUMER_REPO=str(dirty), GRAPH_CONSUMER_TESTS="tests")
    assert code == 1 and counts == {"failed": 1, "passed": 2} and "added made-by-a-test" in out
    assert "test_no_entry_of_the_checkout_differs_after_the_run" in out
    assert run()[:2] == (0, {"skipped": 3})


def test_summary_counts_reads_pytests_last_line():
    counts = consumer_check.summary_counts
    assert counts("12 passed in 3.76s") == {"passed": 12}
    assert counts("9 passed, 1 skipped, 1 warning in 5.42s") == {"passed": 9, "skipped": 1}
    assert counts("3 failed, 2 passed, 2 errors in 1.00s") == {"failed": 3, "passed": 2, "error": 2}
    assert counts("1 error in 0.10s") == {"error": 1}
    assert counts("no tests ran in 0.00s") == {}
