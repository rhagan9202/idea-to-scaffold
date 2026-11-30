"""Unit tests: one function or class at a time, with no git, no subprocess and no network.

Hypothesis profiles: `dev` (the default) runs 100 examples per property; `ci` runs 300 and prints the seed of any
failure so it can be replayed. Pick one with HYPOTHESIS_PROFILE."""
from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

settings.register_profile("dev", max_examples=100, deadline=None)
settings.register_profile("ci", max_examples=300, deadline=None, print_blob=True,
                          suppress_health_check=[HealthCheck.too_slow])
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "dev"))
