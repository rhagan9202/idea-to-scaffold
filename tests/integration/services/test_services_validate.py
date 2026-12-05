"""`its validate` reports a `gate.services` that isn't well formed (R12)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from idea_to_scaffold.cli import main


def _validate(capsys, plan: Path, gate: str) -> tuple[int, dict]:
    manifest = plan / "package.yaml"
    manifest.write_text(manifest.read_text(encoding="utf-8") + "\n" + gate, encoding="utf-8")
    capsys.readouterr()
    code = main(["validate", str(plan), "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_r12_validate_accepts_well_formed_services(plan, capsys):
    code, report = _validate(capsys, plan, "gate:\n  services:\n    compose: compose.yaml\n    start: [db]\n")
    assert code == 0 and not [e for e in report["errors"] if "services" in e]


@pytest.mark.parametrize("gate, problem", [
    ("gate:\n  services: db\n", "package.yaml: gate.services must be a mapping (compose, start, acceptance, migrate), not str"),
    ("gate:\n  services:\n    start: [db, db]\n", "package.yaml: gate.services.start names db twice"),
    ("gate:\n  services:\n    compose: ../compose.yaml\n    start: [db]\n",
     "package.yaml: gate.services.compose '../compose.yaml' can't leave the repository (..)"),
])
def test_r12_validate_fails_on_services_that_arent_well_formed(plan, capsys, gate, problem):
    code, report = _validate(capsys, plan, gate)
    assert code != 0 and problem in report["errors"]


@pytest.mark.parametrize("gate", ["", "gate: 5\n", "gate:\n  timeout: 60\n"])
def test_r12_validate_says_nothing_about_services_when_none_are_asked_for(plan, capsys, gate):
    code, report = _validate(capsys, plan, gate)
    assert code == 0 and not [e for e in report["errors"] + report["warnings"] if "services" in e]
