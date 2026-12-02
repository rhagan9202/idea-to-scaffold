from __future__ import annotations

from pathlib import Path

import pytest

from .real import install


@pytest.fixture(scope="session")
def installed(tmp_path_factory) -> Path:
    """A TypeScript repository from the skeleton with its dependencies installed; tests copy it before changing it."""
    return install(tmp_path_factory.mktemp("ts") / "repo")


@pytest.fixture(scope="session")
def installed_react(tmp_path_factory) -> Path:
    """A React repository from the skeleton with its dependencies installed; tests copy it before changing it."""
    return install(tmp_path_factory.mktemp("react") / "repo", "react")
