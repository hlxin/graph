# Consumer check

SCALE's and STATES's adapters are staged in this repository, each with parity tests against the application's own
code. An application can instead keep its adapter in its own repository, with its own tests of it. Those tests were
written against a released runtime. This check runs them, unchanged, against the runtime of this working tree, so
that a change here is tried on the application before it is released.

It is the same check for any such application, and names none: the checkout and the tests come from the environment.

| Variable | What it names |
| --- | --- |
| `GRAPH_CONSUMER_REPO` | the application's checkout; the tests run from it |
| `GRAPH_CONSUMER_TESTS` | the tests to run, as pytest takes them, relative to the checkout and separated by spaces |
| `GRAPH_CONSUMER_PYTHONPATH` | optional: directories of the checkout to import from, after this working tree's `src` (default: its `src`, when it has one) |
| `GRAPH_CONSUMER_MAX_SKIPPED` | optional: how many of the tests may be skipped (default: none) |

## What is checked

- In the checkout, `graph_runtime` is this working tree's: its `src` comes first on the path, before a
  `graph-runtime-sci` the environment may have installed.
- The named tests pass. A skipped test did not run, and an application's tests commonly skip when `graph_runtime`
  cannot be imported, so a skip fails the check unless `GRAPH_CONSUMER_MAX_SKIPPED` allows it; each skip is printed
  with its reason.
- No entry of the checkout differs after the run. The check lists every file, link and directory under the checkout
  before and after (files by size and modification time, links by target), and fails on any that was added, removed
  or changed, naming them.

## What it does to the checkout

The check does not make the checkout read-only, and cannot. The tests are the application's, run as they are, with
the user's permissions: they can write into the checkout or anywhere else. The check sets `PYTHONDONTWRITEBYTECODE`
and turns off pytest's cache, which stops the two writes a test run makes by itself, and it runs no git command
(`git status` can rewrite a repository's index). Everything else it can only report afterwards, and the report has
limits:

- a file rewritten to the same size, with its modification time put back, is not seen
- a file made and removed during the run is not seen
- nothing outside the checkout is looked at (temporary directories, caches, a home directory, a database, a network)
- a change is not attributed: an edit by someone else at work in the checkout during the run fails the check too
- a write that is reported has still happened; the check undoes nothing

So a pass says that the listing was the same before and after, not that nothing was written. Use a checkout whose
tests are known to keep to themselves, or a copy of it. `tests/test_consumer_check.py` tries each of these, and the
failures the check must report, on synthetic checkouts in a temporary directory.

## Running it

The interpreter that runs the check also runs the application's tests, so it needs pytest and what the application
imports: the application's own environment, or any other that has them.

```bash
PYTHONDONTWRITEBYTECODE=1 GRAPH_CONSUMER_REPO=/a/checkout GRAPH_CONSUMER_TESTS="tests/test_adapter.py" \
  /its/python -m pytest integrations/consumer -p no:cacheprovider -s
```

Without the two variables the check skips and says so. `consumer_check.check(repo, tests)` is the same check as a
function, returning its report.

## What it does not show

It shows that the application's tests pass on this runtime, and nothing beyond what they cover. Whether the application accepts a new release
(its pins, the contracts its adapter lists) is the application's decision.
