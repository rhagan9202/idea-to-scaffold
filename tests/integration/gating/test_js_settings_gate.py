"""The gate on a branch that changes the settings of Vitest, Playwright, ESLint or TypeScript (R6)."""
from __future__ import annotations

from pathlib import Path

import pytest

from idea_to_scaffold import gate
from idea_to_scaffold.package import Package
from idea_to_scaffold.scaffold import NODE_LINT_WARN, gate_block

from ...test_gate import TEST, claim, finish, older_project  # noqa: F401 - fixtures
from ...test_landing import git_identity, py, repo  # noqa: F401 - fixtures
from ...test_parallel import git, set_field, waive
from ...test_trust_boundary import common_dir

STRICT = '{\n  "compilerOptions": {\n    "strict": true\n  }\n}\n'
LOOSE = STRICT.replace("true", "false")
SETTINGS = {
    "tsconfig.json": (STRICT, LOOSE, "lint_config_changed", "TypeScript"),
    "eslint.config.js": ("export default [{ rules: { eqeqeq: 'error' } }];\n", "export default [];\n",
                         "lint_config_changed", "ESLint"),
    "vitest.acceptance.config.ts": ("export default { test: { include: ['tests/acceptance/**'] } };\n",
                                    "export default { test: { include: [] } };\n", "test_config_changed", "Vitest"),
    "playwright.config.ts": ("export default { testDir: 'e2e' };\n", "export default { testDir: 'none' };\n",
                             "test_config_changed", "Playwright"),
}


def _with_settings(repo: Path, tree: Path, *, older: bool = False) -> None:  # noqa: F811
    """Put every settings file on main and in the claim's worktree, inside the item's Touches."""
    for name, (before, _, _, _) in SETTINGS.items():
        (repo / name).write_text(before)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "settings")
    set_field(repo, "T-2.1", "Touches", f"`src/streak/store.py`, `{TEST}`, " + ", ".join(f"`{n}`" for n in SETTINGS))
    if older:
        older_project(repo)
    git(tree, "merge", "-q", "main")


@pytest.mark.parametrize("name", sorted(SETTINGS))
def test_r6_a_new_scaffold_refuses_a_branch_that_changes_a_settings_file(claim, repo, capsys, name):  # noqa: F811
    _with_settings(repo, claim)
    _, after, kind, tool = SETTINGS[name]
    (claim / name).write_text(after)
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 12 and out["error"]["code"] == "test_changes", out
    [finding] = out["error"]["findings"]
    assert (finding["kind"], finding["file"], finding["mode"]) == (kind, name, "enforce")
    assert finding["message"].startswith(f"{name} changes the {tool} settings, which decide ")


def test_r6_a_branch_that_leaves_the_settings_alone_passes(claim, repo, capsys):  # noqa: F811
    _with_settings(repo, claim)
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 0 and out["findings"] == [], out


@pytest.mark.parametrize("name", ["tsconfig.json", "eslint.config.js"])
def test_r6_an_older_project_is_warned_about_lint_settings_and_not_refused(claim, repo, capsys, name):  # noqa: F811
    _with_settings(repo, claim, older=True)
    (claim / name).write_text(SETTINGS[name][1])
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 0, out
    assert [(f["kind"], f["file"], f["mode"]) for f in out["findings"]] == [("lint_config_changed", name, "warn")]


def test_r6_the_lead_can_waive_a_lint_settings_change_with_the_test_changes(claim, repo, capsys):  # noqa: F811
    _with_settings(repo, claim)
    (claim / "tsconfig.json").write_text(LOOSE)
    waive(repo, "T-2.1", "test-changes", reason="strict comes back with T-3.1")
    git(claim, "merge", "-q", "main")
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 0 and out["override"]["waived"] == ["lint_config_changed"], out


def test_r6_the_lint_script_in_package_json_is_a_lint_settings_change(claim, repo, capsys):  # noqa: F811
    (repo / "package.json").write_text('{"scripts": {"test": "vitest run", "lint": "eslint ."}}\n')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "package.json")
    set_field(repo, "T-2.1", "Touches", f"`src/streak/store.py`, `{TEST}`, `package.json`")
    git(claim, "merge", "-q", "main")
    (claim / "package.json").write_text('{"scripts": {"test": "vitest run", "lint": "true"}}\n')
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 12, out
    assert [(f["kind"], f["message"]) for f in out["error"]["findings"] if f["file"] == "package.json"] == [
        ("lint_config_changed", "package.json changes the lint or type-check script or the ESLint settings")]


@pytest.mark.parametrize("name", ["eslint.config.js", "tsconfig.json", "vitest.setup.ts", "apps/web/tsconfig.app.json"])
def test_r6_a_settings_file_hidden_from_git_is_found(claim, capsys, name):  # noqa: F811
    exclude = common_dir(claim) / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text((exclude.read_text() if exclude.exists() else "") + f"\n{Path(name).name}\n")
    (claim / name).parent.mkdir(parents=True, exist_ok=True)
    (claim / name).write_text("{}\n")
    (claim / "node_modules/pkg").mkdir(parents=True)
    (claim / "node_modules/pkg" / Path(name).name).write_text("{}\n")  # an installed package's: left alone
    assert Path(name).name not in git(claim, "status", "--porcelain")  # git doesn't show it
    code, out = finish(claim, "--no-verify", "--check", capsys=capsys)
    assert code == 12, out
    assert [f["file"] for f in out["error"]["findings"] if f.get("hidden")] == [name]


# --- what a new scaffold sets ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("language, line", [
    ("typescript", "    lint_config_changed: enforce\n"),
    ("ts", "    lint_config_changed: enforce\n"),
    ("python", "    lint_config_changed: enforce\n"),
    ("node", f"    lint_config_changed: warn  # {NODE_LINT_WARN}\n"),
    ("javascript", f"    lint_config_changed: warn  # {NODE_LINT_WARN}\n"),
])
def test_r6_a_new_scaffold_enforces_the_check_except_where_the_skeleton_has_no_lint_script(repo, language, line):  # noqa: F811
    pkg = Package.load(repo)
    assert pkg.language == "python"
    pkg.manifest["stack"]["language"] = language
    assert line in gate_block(pkg)


def test_r6_the_streak_scaffold_enforces_it(repo):  # noqa: F811
    assert gate.Policy.of(Package.load(repo).manifest, "here").mode("lint_config_changed") == "enforce"
