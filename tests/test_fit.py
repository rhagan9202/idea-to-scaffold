"""Phase 17: the node stack and the planning prompts fit. A package's commands and items are checked against the stack
they run on (`fit.py`), `its new --stack node` writes commands that work, sizing counts code and asks for Touches, an
open item needs Touches (`gate.checks.no_touches`), planning docs are the lead's to change, and the phase gate: a
fresh run of the Punchcard plan reaches its first landed item with no incident that is the tool's fault."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from idea_to_scaffold import fit, mutation
from idea_to_scaffold.backlog import load_backlog, load_proposals
from idea_to_scaffold.cli import main
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import scaffold
from idea_to_scaffold.sizing import sizing
from idea_to_scaffold.validate import validate

from .conftest import ROOT
from .test_landing import git_identity, py, repo  # noqa: F401 - git_identity is autouse: commits need a name
from .test_parallel import git, run_json, set_field

PUNCHCARD = ROOT / "examples" / "punchcard" / "chat-export.md"
GLOB = 'node --test "tests/acceptance/**/*.test.js"'
needs_node = pytest.mark.skipif(shutil.which("node") is None or shutil.which("npm") is None,
                                reason="needs node and npm on PATH")


@pytest.fixture
def punchcard(tmp_path: Path, golden) -> Path:
    """The Punchcard example (a Node plan), imported into a fresh package folder."""
    def build(folder: Path) -> Path:
        dest = folder / "punchcard-plan"
        assert main(["import", str(PUNCHCARD), "--into", str(dest)]) == 0
        return dest
    return golden("punchcard-plan", build, tmp_path)


def manifest_set(root: Path, name: str, value: str) -> None:
    """Set commands.<name> in a planning package's package.yaml (added when it isn't there)."""
    path = root / "package.yaml"
    lines = path.read_text().splitlines()
    lines = [ln for ln in lines if not ln.startswith(f"  {name}: ")]
    at = lines.index("commands:") + 1
    lines.insert(at, f"  {name}: {json.dumps(value)}")
    path.write_text("\n".join(lines) + "\n")


def item_field(root: Path, ident: str, name: str, value: str, backlog: str = "planning/07-backlog.md") -> None:
    path = root / backlog
    text = path.read_text()
    head = text.index(f"### {ident} ")
    end = text.find("\n### ", head + 1)
    end = len(text) if end == -1 else end
    lines = [ln for ln in text[head:end].split("\n") if not ln.startswith(f"- **{name}:**")]
    lines.insert(1, f"- **{name}:** {value}")
    path.write_text(text[:head] + "\n".join(lines) + text[end:])


def fit_warnings(root: Path) -> list[str]:
    return fit.warnings(Package.load(root))


# --- the setups behind round 5's tool-fault incidents -----------------------------------------------------------

def test_the_punchcard_example_fits_its_stack(punchcard: Path):
    report = validate(Package.load(punchcard))
    assert report.valid and report.ready, report.errors
    assert fit_warnings(punchcard) == []  # T-1.1 adds the lint script, with package.json in its Touches


def test_a_folder_given_to_node_test_is_warned_with_the_glob_that_works(punchcard: Path):
    manifest_set(punchcard, "acceptance", "node --test tests/acceptance/")  # B1: what the plan first had
    found = fit_warnings(punchcard)
    assert len(found) == 1 and "node --test takes files or globs, not a folder" in found[0], found
    assert GLOB in found[0]
    manifest_set(punchcard, "acceptance", "node --test tests/acceptance")  # no slash, still a folder
    assert "not a folder" in fit_warnings(punchcard)[0]
    manifest_set(punchcard, "acceptance", "node --test tests/acceptance/**/*.test.js")
    found = fit_warnings(punchcard)
    assert len(found) == 1 and "unquoted" in found[0] and "one folder deep" in found[0], found
    manifest_set(punchcard, "acceptance", GLOB)
    assert fit_warnings(punchcard) == []


def test_a_verify_that_runs_a_folder_is_warned(punchcard: Path):
    item_field(punchcard, "T-1.2", "Verify", "`node --test tests/`")
    found = fit_warnings(punchcard)
    assert len(found) == 1 and found[0].startswith("T-1.2's Verify runs `node --test tests/`"), found


def test_a_test_command_that_runs_the_held_out_tests_is_warned(punchcard: Path):
    for command in ("node --test", 'node --test "tests/**/*.test.js"', "node --test tests/acceptance/x.test.js"):
        manifest_set(punchcard, "test", command)  # B2: node's defaults find every *.test.js
        found = [w for w in fit_warnings(punchcard) if w.startswith("commands.test")]
        assert any("runs the held-out tests in tests/acceptance/ too" in w for w in found), (command, found)
    manifest_set(punchcard, "test", 'node --test "tests/*.test.js" "tests/!(acceptance)/**/*.test.js"')
    assert fit_warnings(punchcard) == []
    manifest_set(punchcard, "test", "npm test")  # the skeleton's script leaves the folder out
    assert fit_warnings(punchcard) == []


def test_a_pytest_command_that_runs_the_held_out_tests_is_warned(plan: Path):
    def held_out(found: list[str]) -> bool:
        return any("runs the held-out tests" in w for w in found)
    manifest_set(plan, "acceptance", "uv run pytest tests/acceptance")
    assert not held_out(fit_warnings(plan))  # the python skeleton's addopts leaves the folder out
    built = scaffold(plan, plan.parent / "out", git=False).path
    assert not held_out(fit_warnings(built))  # and the built's pyproject.toml says so
    pyproject = built / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace('addopts = "--ignore=tests/acceptance"\n', ""))
    assert held_out(fit_warnings(built))
    manifest = built / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace('test: "uv run pytest"',
                                                     'test: "uv run pytest --ignore=tests/acceptance"'))
    assert not held_out(fit_warnings(built))


def test_a_script_package_json_lacks_is_warned(punchcard: Path, tmp_path: Path):
    item_field(punchcard, "T-1.1", "Touches", "`bin/`, `src/index.js`, `tests/smoke.test.js`")
    found = fit_warnings(punchcard)  # no item can add the lint script now
    assert len(found) == 1 and found[0].startswith("commands.lint runs `npm run lint`, but the node skeleton's "
                                                   "package.json has no lint script (its scripts: test)"), found
    manifest_set(punchcard, "lint", "true")
    assert fit_warnings(punchcard) == []
    manifest_set(punchcard, "lint", "npm run lint")
    item_field(punchcard, "T-1.1", "Touches", "`package.json`, `bin/`, `src/index.js`, `tests/smoke.test.js`")
    built = scaffold(punchcard, tmp_path / "out", git=False).path
    found = fit_warnings(built)  # in the repository, package.json is what counts
    assert found == [w for w in found if "has no lint script" in w] and len(found) == 1, found
    package = built / "package.json"
    data = json.loads(package.read_text())
    data["scripts"]["lint"] = "node --check src/index.js"
    package.write_text(json.dumps(data))
    assert fit_warnings(built) == []


def test_no_acceptance_command_is_warned_with_the_stacks(punchcard: Path, plan: Path):
    path = punchcard / "package.yaml"
    path.write_text("\n".join(ln for ln in path.read_text().splitlines() if not ln.startswith("  acceptance:")))
    found = fit_warnings(punchcard)
    assert len(found) == 1 and "never run the held-out tests" in found[0] and GLOB in found[0], found
    assert any("acceptance: 'uv run pytest tests/acceptance'" in w for w in fit_warnings(plan))


def test_a_verify_that_isnt_one_backticked_command_is_warned(punchcard: Path):
    item_field(punchcard, "T-1.2", "Verify", "node --test tests/time.test.js")  # B3: what propose used to write
    item_field(punchcard, "T-1.3", "Verify", "`node --test tests/config.test.js` passes")
    item_field(punchcard, "T-1.4", "Verify", "manual: compare with the November invoice")
    found = fit_warnings(punchcard)
    assert len(found) == 2, found
    assert found[0] == ("T-1.2: Verify 'node --test tests/time.test.js' isn't in backticks, so its done doesn't run it; "
                        "write it as `node --test tests/time.test.js`")
    assert found[1].startswith("T-1.3: Verify has a command in backticks and other words too")


def test_a_touches_path_git_ignores_is_warned(punchcard: Path, tmp_path: Path):
    built = scaffold(punchcard, tmp_path / "out", git=True).path
    set_field(built, "T-1.5", "Touches", "`src/parse.js`, `tests/fixtures/logs/two-weeks.log`, `coverage/report.txt`")
    found = [w for w in fit_warnings(built) if "Touches" in w]  # a .log fixture under tests/ is committed now;
    assert found[0].startswith("T-1.5: Touches coverage/report.txt is ignored by git (.gitignore:"), found  # coverage/
    # still is
    assert "!coverage/report.txt" in found[0]


def test_reaches_tells_the_globs_that_run_a_folder():
    folder = "tests/acceptance"
    for arg in ("tests/**/*.test.js", "**/*.test.js", "tests/", "tests", ".", "tests/acceptance/T-1.1/a.test.js",
                '"tests/acceptance/**/*.test.js"', "tests/acc*/**"):
        assert fit.reaches(arg, folder), arg
    for arg in ('"tests/*.test.js"', "tests/!(acceptance)/**/*.test.js", "src/**/*.test.js", "tests/unit/**/*.js",
                "tests/test_x.py"):
        assert not fit.reaches(arg, folder), arg


# --- its new --stack, and the prompts --------------------------------------------------------------------------

def test_new_writes_the_node_stacks_commands(tmp_path: Path, capsys):
    dest = tmp_path / "plan"
    assert main(["new", str(dest), "--stack", "node"]) == 0
    manifest = Package.load(dest).manifest
    assert manifest["stack"]["language"] == "node" and manifest["stack"]["runtime"] == "22"
    assert manifest["commands"] == {"setup": "npm install", "test": "npm test", "lint": "true", "acceptance": GLOB,
                                    "run": ""}
    assert fit_warnings(dest) == []
    python = tmp_path / "py"
    assert main(["new", str(python)]) == 0
    assert Package.load(python).manifest["commands"]["acceptance"] == "uv run pytest tests/acceptance"


def test_the_prompts_teach_the_stacks_and_the_clarification_rule():
    stages = ROOT / "prompts" / "stages"
    primer = (stages / "00-primer.md").read_text()
    assert "## Stacks" in primer and GLOB in primer and "never a folder" in primer
    agents = (stages / "07-agents.md").read_text()
    assert "its block <ID> --reason" in agents and "Don't edit `docs/planning/`" in agents
    assert "acceptance}" in agents  # package.yaml's commands name the held-out tests
    export = (stages / "08-export.md").read_text()
    assert "only the files that changed" in export and "every file in the package" not in export
    plan = (stages / "06-project-plan.md").read_text()
    assert "`T-1.<n>`" in plan and "optional but strongly recommended" not in plan
    playbook = (ROOT / "src/idea_to_scaffold/templates/package/playbooks/update-plan.md").read_text()
    assert "goes in with the work" not in playbook and "its block <ID>" in playbook
    template = (ROOT / "src/idea_to_scaffold/templates/package/AGENTS.md").read_text()
    assert "light path" not in template and "clarification that changes no ID" not in template


# --- sizing and Touches -----------------------------------------------------------------------------------------

def test_sizing_counts_code_and_asks_for_touches_and_verify(punchcard: Path):
    flagged = {w["id"]: w["kind"] for w in sizing(Package.load(punchcard))["warnings"]}
    assert "T-1.3" not in flagged  # code, error class, test and fixtures: two code paths (G13)
    assert flagged.get("T-1.1") == "too_many_touches"  # four code paths, without the lockfile and the test
    item_field(punchcard, "T-1.2", "Touches", "—")
    item_field(punchcard, "T-1.4", "Verify", "—")
    out = {(w["id"], w["kind"]): w["message"] for w in sizing(Package.load(punchcard))["warnings"]}
    assert ("T-1.2", "no_touches") in out
    assert "runs only the package's test and lint" in out[("T-1.4", "no_verify")]  # not "can't check it" (R4)


def test_an_open_item_with_no_touches_is_a_warning_then_an_error(punchcard: Path):
    item_field(punchcard, "T-1.2", "Touches", "—")
    report = validate(Package.load(punchcard))
    assert report.valid and any(w.startswith("T-1.2 has no Touches") for w in report.warnings), report.warnings
    path = punchcard / "package.yaml"
    path.write_text(path.read_text() + "gate:\n  checks:\n    no_touches: enforce\n")
    report = validate(Package.load(punchcard))
    assert not report.valid and any(e.startswith("T-1.2 has no Touches") for e in report.errors), report.errors


def test_a_scaffold_enforces_touches_once_every_open_item_has_them(punchcard: Path, plan: Path, tmp_path: Path):
    built = scaffold(punchcard, tmp_path / "a", git=False).path
    assert "    no_touches: enforce\n" in (built / "docs/planning/package.yaml").read_text()
    result = scaffold(plan, tmp_path / "b", git=False)  # the Streak plan's items have no Touches yet
    assert "    no_touches: warn  # enforce it once every open item has Touches" in (
        result.path / "docs/planning/package.yaml").read_text()
    assert any("gate.checks.no_touches is left at warn" in w for w in result.warnings)


def test_propose_writes_verify_and_touches_in_backticks(punchcard: Path, capsys):
    code, out = run_json(capsys, "propose", "Daily billing cap", "--dir", str(punchcard), "--satisfies", "FR-008",
                         "--verify", "node --test tests/cap.test.js",
                         "--touches", "src/config.js, src/bill.js, tests/cap.test.js")
    assert code == 0, out
    _, item = next((p, i) for p, i in load_proposals(Package.load(punchcard)) if i.id == out["id"])
    assert item.verify_command == "node --test tests/cap.test.js"  # B3: it is a Verify command now
    assert item.touches == ["src/config.js", "src/bill.js", "tests/cap.test.js"]
    assert item.get("Touches") == "`src/config.js`, `src/bill.js`, `tests/cap.test.js`"


# --- planning docs are the lead's, and the gate enforces Touches ----------------------------------------------

@pytest.fixture
def node_repo(punchcard: Path, tmp_path: Path, golden) -> Path:
    """Punchcard scaffolded, with cheap commands so the gate's checks need no node."""
    def build(folder: Path) -> Path:
        root = scaffold(punchcard, folder / "out", git=True).path
        manifest = root / "docs/planning/package.yaml"
        text = manifest.read_text()
        for name in ("setup", "test", "lint"):
            text = "\n".join(f"  {name}: {json.dumps(py('print(0)'))}" if ln.startswith(f"  {name}: ") else ln
                             for ln in text.splitlines()) + "\n"
        manifest.write_text(text.replace("  mutation: warn\n", "  mutation: off\n"))
        git(root, "commit", "-qam", "cheap checks")
        set_field(root, "T-1.1", "Status", "done")
        return root
    return golden("punchcard-repo", build, tmp_path)


def test_a_planning_doc_edit_on_an_items_branch_is_refused(node_repo: Path, capsys):
    code, out = run_json(capsys, "start", "T-1.2", str(node_repo), "--worktree")
    assert code == 0, out
    tree = Path(out["claim"]["worktree"])
    (tree / "src/time.js").write_text("export const minutes = (h) => h * 60;\n")
    requirements = tree / "docs/planning/03-requirements.md"
    requirements.write_text(requirements.read_text() + "\nA clarification.\n")  # the old light path (B6)
    code, out = run_json(capsys, "done", str(tree), "--no-verify")
    assert code != 0 and out["error"]["code"] == "outside_touches", out
    assert "docs/planning/03-requirements.md" in out["error"]["message"]
    assert "through the lead" in out["error"]["message"] and "its block T-1.2" in out["error"]["message"]


def test_a_planning_doc_edit_is_refused_even_with_no_touches(node_repo: Path, capsys):
    set_field(node_repo, "T-1.2", "Touches", "—")
    manifest = node_repo / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace("    no_touches: enforce\n", "    no_touches: warn\n"))
    git(node_repo, "commit", "-qam", "no_touches warns")
    code, out = run_json(capsys, "start", "T-1.2", str(node_repo), "--worktree")
    assert code == 0, out
    tree = Path(out["claim"]["worktree"])
    (tree / "src/time.js").write_text("export const minutes = (h) => h * 60;\n")
    requirements = tree / "docs/planning/03-requirements.md"
    requirements.write_text(requirements.read_text() + "\nA clarification.\n")
    code, out = run_json(capsys, "done", str(tree), "--no-verify")
    assert code != 0 and out["error"]["code"] == "outside_touches", out
    found = {f["kind"]: f for f in out["error"]["findings"]}
    assert found["outside_touches"]["files"] == ["docs/planning/03-requirements.md"]
    warned = {w["kind"] for w in out["error"]["warnings"]}
    assert "no_touches" in warned  # warn mode: said, not refused


def test_an_item_with_no_touches_is_refused_under_enforce(node_repo: Path, capsys):
    set_field(node_repo, "T-1.2", "Touches", "—")
    code, out = run_json(capsys, "start", "T-1.2", str(node_repo), "--worktree")
    assert code == 1 and out["error"]["code"] == "incomplete" and out["error"]["missing"] == ["Touches"], out


def test_gate_audit_doesnt_count_a_missing_touches_line_as_a_catch(repo: Path, capsys, monkeypatch):  # noqa: F811
    from idea_to_scaffold import audit
    set_field(repo, "T-2.1", "Touches", "—")
    manifest = repo / "docs/planning/package.yaml"
    manifest.write_text(re.sub(r"(?m)^    no_touches: warn.*$", "    no_touches: enforce", manifest.read_text()))
    git(repo, "commit", "-qam", "no_touches enforces")
    blind = audit.Variant("blind_runtime", "a change only a run could catch", ("no_such_kind",),
                          lambda t: audit._write(t, "src/streak/extra.py", "x = 1\n"), runs=True)
    monkeypatch.setattr(audit, "VARIANTS", [blind])
    code, out = run_json(capsys, "gate-audit", "T-2.1", str(repo))
    assert code == 10 and out["missed"] == ["blind_runtime"], out  # judged by its run, not refused before it
    assert "no_touches" in out["variants"][0]["found"]  # reported, but the item's, not the variant's


def test_promote_commits_only_what_it_wrote(node_repo: Path, capsys):
    requirements = node_repo / "docs/planning/03-requirements.md"
    requirements.write_text(requirements.read_text() + "\nThe lead's edit, not committed yet.\n")
    assert main(["propose", "Daily billing cap", "--dir", str(node_repo), "--satisfies", "FR-008", "--do", "cap it",
                 "--done-when", "a test shows it", "--verify", "node --test tests/cap.test.js",
                 "--touches", "src/cap.js, tests/cap.test.js"]) == 0
    code, out = run_json(capsys, "promote", "T-new-daily-billing-cap", str(node_repo))
    assert code == 0 and out["committed"], out
    assert out["left_uncommitted"] == ["docs/planning/03-requirements.md"]  # G11: the person's edit stays theirs
    shown = git(node_repo, "show", "--name-only", "--format=", "HEAD").split()
    assert "docs/planning/07-backlog.md" in shown and "docs/planning/03-requirements.md" not in shown, shown
    assert git(node_repo, "status", "--porcelain") == "M docs/planning/03-requirements.md"


def test_a_hashbang_is_never_mutated():
    text = "#!/usr/bin/env node\nconst a = b + c;\n"
    made = {(m.line, m.old) for m in mutation.js_mutants("bin/x.js", text, {1, 2})}
    assert made == {(2, "+")}, made


# --- the phase gate ----------------------------------------------------------------------------------------------

@needs_node
def test_the_punchcard_plan_reaches_its_first_landed_item(punchcard: Path, tmp_path: Path, capsys):
    """Import, validate, scaffold, start T-1.1, do its work as an agent would, done, land: no step fails for a reason
    that is the tool's, the held-out tests included (none are there yet, so land doesn't run them)."""
    report = validate(Package.load(punchcard))
    assert report.ready and fit_warnings(punchcard) == [], report.warnings
    root = scaffold(punchcard, tmp_path / "code", git=True).path
    manifest = root / "docs/planning/package.yaml"
    manifest.write_text(manifest.read_text().replace("  mutation: warn\n", "  mutation: off\n"))
    git(root, "commit", "-qam", "no strength check in the test")
    # the lead writes a later item's held-out test first: neither npm test nor T-1.1's land may run it
    held = root / "tests/acceptance/T-1.2/time.test.js"
    held.parent.mkdir(parents=True)
    held.write_text('import { test } from "node:test";\nimport assert from "node:assert/strict";\n\n'
                    'test("FR-002 AC1 not written yet", () => {\n  assert.fail("T-1.2 is not done");\n});\n')
    git(root, "add", "-A")
    git(root, "commit", "-qm", "held-out test for T-1.2")

    code, out = run_json(capsys, "start", "T-1.1", str(root), "--worktree", "--agent", "claude")
    assert code == 0 and out["setup"]["passed"], out
    tree = Path(out["claim"]["worktree"])
    (tree / "bin").mkdir()
    (tree / "bin/punchcard.js").write_text('#!/usr/bin/env node\nimport { version } from "../src/index.js";\n\n'
                                           'if (process.argv.includes("--version")) {\n  console.log(version);\n}\n')
    smoke = tree / "tests/smoke.test.js"
    smoke.write_text(smoke.read_text().replace('import assert from "node:assert/strict";\n',
                                               'import assert from "node:assert/strict";\n'
                                               'import { execFileSync } from "node:child_process";\n')
                     + '\ntest("NFR-001 punchcard --version prints the version", () => {\n'
                       '  const out = execFileSync(process.execPath, ["bin/punchcard.js", "--version"], '
                       '{ encoding: "utf8" });\n  assert.equal(out.trim(), "0.1.0");\n});\n')
    package = tree / "package.json"
    data = json.loads(package.read_text())
    data["bin"] = {"punchcard": "bin/punchcard.js"}
    data["scripts"]["lint"] = "node --check bin/punchcard.js"
    package.write_text(json.dumps(data, indent=2) + "\n")
    code, out = run_json(capsys, "done", str(tree))
    assert code == 0 and out["status"] == "done", out
    assert [c["name"] for c in out["checks"]] == ["verify", "lint"] and all(c["passed"] for c in out["checks"])
    assert out["checks"][0]["results"]["tests"] == 2  # the smoke tests, not the held-out one
    git(tree, "add", "-A")
    git(tree, "commit", "-qm", "chore(setup): bin entry, lint script and smoke test [T-1.1]")

    code, out = run_json(capsys, "land", "--dir", str(root))
    assert code == 0, out
    landed = out["landed"][0]
    assert landed["landed"] and landed["id"] == "T-1.1", landed
    assert not any(c["name"] == "acceptance" for c in landed["checks"])  # T-1.2's tests wait for T-1.2
    # the Node skeleton has no lint script, so writing one is expected of the first item: noted, not refused (R6)
    assert [(w["kind"], w["file"], w["mode"]) for w in landed["warnings"]] == [
        ("lint_config_changed", "package.json", "warn")], landed["warnings"]
    assert next(i for i in load_backlog(Package.load(root)) if i.id == "T-1.1").status == "done"
    assert fit_warnings(root) == []  # package.json has the lint script now
