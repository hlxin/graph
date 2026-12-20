"""The consumer check runs an application's own tests against this working tree's runtime, for an application that
keeps its adapter and the tests of it in its own repository (integrations/consumer/README.md). ``GRAPH_CONSUMER_REPO``
names the checkout and ``GRAPH_CONSUMER_TESTS`` the tests; the interpreter that runs this check also runs them, so it
needs what the application imports, and pytest. The tests are the application's and may write: the check reports
what differs in the checkout afterwards, and prevents nothing."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(scope="session")
def consumer_report() -> dict:
    """The report of one run of the check on the checkout and tests the environment names."""
    import consumer_check
    named, tests = os.environ.get("GRAPH_CONSUMER_REPO"), os.environ.get("GRAPH_CONSUMER_TESTS", "").split()
    if not named or not tests:
        pytest.skip("GRAPH_CONSUMER_REPO and GRAPH_CONSUMER_TESTS name no consumer checkout and tests")
    repo = Path(named).resolve()
    if not repo.is_dir():
        pytest.skip(f"{repo} is not a directory")
    beside = os.environ.get("GRAPH_CONSUMER_PYTHONPATH")
    extra = beside.split(os.pathsep) if beside is not None else (["src"] if (repo / "src").is_dir() else [])
    return consumer_check.check(repo, tests, path=[str(repo / d) for d in extra if d],
                                max_skipped=int(os.environ.get("GRAPH_CONSUMER_MAX_SKIPPED", "0")))
