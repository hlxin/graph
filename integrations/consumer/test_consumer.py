"""An application's own tests of its use of GRAPH, run unchanged against this working tree's runtime.

SCALE's and STATES's adapters are staged in this repository with parity tests. An application that keeps its adapter
in its own repository has its own tests of it, written against a released runtime. This check runs those tests with
the runtime of this working tree instead, so that a change here is tried on the application before a release, and
says what it ran: the runtime the application imported, how many tests passed and were skipped, and which entries
of the checkout differ afterwards. The tests are the application's: they may write, and the check only reports it
(consumer_check.py says what the report can and cannot show; tests/test_consumer_check.py tries it on synthetic
checkouts).
"""

from __future__ import annotations

from graph_runtime import CONTRACT, __version__


def problems(report: dict, kind: str) -> str:
    return "\n".join(text for k, text in report["problems"] if k == kind)


def test_the_consumer_imports_this_working_tree(consumer_report):
    """In the consumer's checkout, ``graph_runtime`` is this working tree's, not an installed release."""
    assert not problems(consumer_report, "runtime")
    assert (consumer_report["version"], consumer_report["contract"]) == (__version__, CONTRACT)


def test_the_consumers_own_tests_pass_on_this_runtime(consumer_report):
    """The named tests pass unchanged. A skipped test did not run, so no more are allowed than
    ``GRAPH_CONSUMER_MAX_SKIPPED`` says (none unless it is set), and each is printed with its reason."""
    assert not problems(consumer_report, "tests")
    print(f"\nconsumer tests on graph-runtime-sci {__version__} ({CONTRACT}): {consumer_report['summary']}",
          *consumer_report["skipped"], sep="\n")


def test_no_entry_of_the_checkout_differs_after_the_run(consumer_report):
    """No file, link or directory of the checkout was added, removed or changed in size or modification time
    between the start and the end of the run: by the tests, or by anyone else at work in the checkout, which this
    cannot tell apart. It does not show that nothing was written (see ``consumer_check.snapshot``)."""
    assert not problems(consumer_report, "checkout")
