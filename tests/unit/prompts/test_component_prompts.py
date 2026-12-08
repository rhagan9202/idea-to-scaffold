"""The planning prompts ask for components and tag backlog items with them (R15)."""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from idea_to_scaffold.components import item_problems, parse_components, parse_names

ROOT = Path(__file__).resolve().parents[3]
STAGES = ROOT / "prompts" / "stages"
TEMPLATES = ROOT / "src" / "idea_to_scaffold" / "templates"


def _stage(name: str) -> str:
    return (STAGES / name).read_text(encoding="utf-8")


def _manifest_example() -> dict:
    """The package.yaml the agents stage shows, as YAML reads it."""
    block = re.search(r"```yaml\n(.*?)```", _stage("07-agents.md"), re.S)
    assert block
    return yaml.safe_load("\n".join(line[3:] for line in block.group(1).splitlines()))


def test_r15_the_architecture_stage_asks_whether_there_are_components_and_what_each_needs():
    text = _stage("04-architecture.md")
    assert "one program or several" in text and "**Repository components** table" in text
    for needed in ("its folder", "its language", "setup, test, lint and typecheck", "can't nest or overlap",
                   "repository root", "`components` in `package.yaml`"):
        assert needed in text, needed


def test_r15_the_manifest_the_agents_stage_shows_declares_components_its_validate_accepts():
    declared = parse_components(_manifest_example()["components"])
    assert declared.problems == [] and declared.names == ["web", "api"]
    assert declared.get("web").path == "apps/web" and declared.get("api").language == "python"
    assert "`test` is required" in _stage("07-agents.md")


def test_r15_the_backlog_stage_shows_an_item_that_names_its_component():
    text = _stage("06-project-plan.md")
    line = re.search(r"- \*\*Components:\*\* (.*)", text)
    assert line and parse_names(line.group(1)) == ["api"]
    # the item the stage shows is one `its validate` accepts against the manifest the agents stage shows
    assert item_problems(parse_names(line.group(1)), "todo", parse_components(_manifest_example()["components"])) == []
    assert "give every `todo` item the names of the ones it changes" in text
    assert "Leave the line out when the repository is one program" in text
    assert "any `todo` item that names none or names one the architecture doesn't have" in text


def test_r15_the_final_check_and_the_skill_look_for_untagged_items():
    assert "`todo` items without a Components line" in _stage("08-export.md")
    assert "items that name a component `package.yaml` doesn't declare" in _stage("08-export.md")
    skill = (ROOT / "prompts/claude-skill/plan-project/SKILL.md").read_text(encoding="utf-8")
    assert "every `todo` item has a Components line naming the ones it changes" in skill


@pytest.mark.parametrize("profile", ["lite", "package"])
def test_r15_the_backlog_template_states_the_components_rule(profile):
    text = (TEMPLATES / profile / "planning/07-backlog.md").read_text(encoding="utf-8")
    assert "- `Components` is only for a package that declares `components` in `package.yaml`" in text
    assert "Every open item needs it then" in text


def test_issue_65_the_plan_is_told_that_verify_runs_with_no_network():
    said = "the gate runs it again with no network, so it must not download anything or build a container image."
    assert said in _stage("06-project-plan.md")
    template = (ROOT / "src/idea_to_scaffold/templates/package/planning/07-backlog.md").read_text(encoding="utf-8")
    assert "The gate runs it again with no\n  network: it must not download anything or build a container image." in template
