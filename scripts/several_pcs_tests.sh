#!/usr/bin/env bash
# The tests of several PCs, each file by itself; one that fails does not hide the others. Needs pytest-timeout.
code=0
for t in one_program cancelled_docs shelf pages_shared pc_api pc_link multi_pc; do
  echo "::group::$t"
  python -m pytest -v --timeout=240 --timeout-method=thread --durations=5 "tests/test_$t.py" || { code=1; echo "::error::test_$t.py"; }
  echo "::endgroup::"
done
exit $code
