"""When a failed test run counts as failing only because its tests couldn't be collected."""
from __future__ import annotations

import pytest

from idea_to_scaffold.gating import _collection_errors


@pytest.mark.parametrize("result, errors", [
    ({"results": {"report": True, "failed": 0, "errors": 2}}, 2),   # nothing failed: two files didn't import
    ({"results": {"report": True, "errors": 1}}, 1),
    ({"results": {"report": True, "failed": 1, "errors": 2}}, 0),   # a test really failed
    ({"results": {"report": True, "failed": 0, "errors": 0}}, 0),   # failed some other way (nothing collected)
    ({"results": {"report": True, "failed": 0}}, 0),
    ({"results": {"report": False, "failed": 0, "errors": 2}}, 0),  # no report to trust
    ({"results": {"errors": 2}}, 0),
    ({"results": None}, 0),
    ({}, 0),                                                        # not a runner its reads a report from
])
def test_collection_errors_counts_errors_only_when_a_report_shows_no_failed_test(result, errors):
    assert _collection_errors(result) == errors
