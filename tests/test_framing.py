"""Phase 16: how the work is framed. Stopping on a test that contradicts the spec is a good outcome, the code wins on
conventions, and AGENTS.md stays short: the lead's workflow lives in HANDOFF.md."""
from __future__ import annotations

from pathlib import Path

import idea_to_scaffold
from idea_to_scaffold import results, start
from idea_to_scaffold.package import AGENTS_SECTIONS, Package
from idea_to_scaffold.validate import AGENTS_BUDGET, agents_prose, validate

from .test_landing import git_identity, repo  # noqa: F401 - fixtures

TEMPLATE = Path(idea_to_scaffold.__file__).parent / "templates/package/AGENTS.md"


def test_the_agents_template_is_short_and_says_the_code_wins_on_conventions():
    text = TEMPLATE.read_text(encoding="utf-8")
    assert agents_prose(text) <= AGENTS_BUDGET - 500, agents_prose(text)  # room for the project's own lines
    assert "On conventions, commands, file paths and layout, the code wins" in text
    assert "That is a good outcome, not a failure" in text
    for lead in ("its land", "its promote", "its renumber", "its claims"):  # the lead's, in HANDOFF.md
        assert lead not in text, lead


def test_validate_warns_when_agents_md_is_over_the_budget(mini: Path):
    agents = mini / "AGENTS.md"
    agents.write_text("# AGENTS.md\n\n" + "".join(f"## {s}\nA line.\n\n" for s in AGENTS_SECTIONS))
    assert not any(w.startswith("AGENTS.md:") for w in validate(Package.load(mini), check_links_current=False).warnings)
    agents.write_text(agents.read_text() + "\n## Conventions\n" + "- a rule an agent rarely needs\n" * 200)
    warnings = validate(Package.load(mini), check_links_current=False).warnings
    assert any(w.startswith("AGENTS.md: ") and "over the 4,000 budget" in w for w in warnings), warnings
    generated = agents.read_text().replace("- a rule an agent rarely needs\n" * 200,
                                           "<!-- its:commands -->\n" + "- x\n" * 2000 + "<!-- /its:commands -->\n")
    agents.write_text(generated)  # generated blocks don't count
    assert not any(w.startswith("AGENTS.md:") for w in validate(Package.load(mini), check_links_current=False).warnings)


def test_the_handoff_has_the_leads_workflow(repo: Path):  # noqa: F811
    handoff = (repo / "HANDOFF.md").read_text()
    assert "## Running several agents (the lead)" in handoff
    assert "its land" in handoff and "its heldout add" in handoff and "its claims" in handoff
    assert "running-several-agents-the-lead" in (repo / "README.md").read_text()


def test_the_agent_prompts_make_stopping_a_good_outcome():
    headless = results.prompt("T-2.1")
    assert "That is a good outcome" in headless and "needs_human" in headless and "the code wins" in headless
    assert not any(c in headless for c in "'\"%|&;<>")  # it reads the same in every launcher
    interactive = start.launch_commands("T-2.1", None)["argv"]["claude"][1]
    assert "stop and say so: that is a good outcome" in interactive
