# Testing standard

Every change to `its` has to show that it does what it should, and nothing else, before anything is built on
top of it. CI enforces the parts a machine can check; the pull request template asks for the rest.

## What every pull request does

1. **Writes the behaviour down first.** List the behaviours the change adds or alters as test cases before writing
   the code. Run each new test without the change and show that it fails, then with the change and show that it
   passes. Say so in the pull request.
2. **Tests in three layers.**
   - *Unit* (`tests/unit/<module>/`): one function or class at a time, with no git, no subprocess and no network.
     Use fakes passed in as arguments rather than patching.
   - *Integration* (`tests/integration/<module>/`): one module against the real thing at its edge (git, pytest, the
     file system), in a temporary folder.
   - *CLI*: at least one test per behaviour a user can see, through `its` itself.
3. **Tests every failure path.** Each new refusal, error message and exit code gets its own test.
4. **Covers its changed lines.** At least 95% of the statements and branches it changed must run under the tests.
   CI measures this with `its_quality.diffcov`.
5. **Passes mutation testing on its changed lines.** CI makes small wrong versions of each changed line (the same
   mutations the `its` gate makes) and runs the unit and integration tests on each. Every mutant must fail them.
   A survivor is either killed with a better test, or the line is marked `# mutation: ok, <reason>` when the change
   can't matter. A mark with no reason fails the check.
6. **Uses property-based tests for parsers and mappers.** Anything that reads outside input (reports, diffs, YAML,
   paths) gets Hypothesis tests on generated input next to its hand-picked cases.
7. **Type-checks new modules strictly.** New and rewritten modules are added to `files` under `[tool.mypy]` in
   `pyproject.toml` and must pass `mypy --strict`.
8. **Tests outside tools twice.** Integrations with tools such as Vitest, Playwright and Docker are tested against
   recorded output (reports, logs) in unit tests, and run for real in at least one CI job. The real runs are the
   tests marked `real_tools` (`tests/integration/stacks/`): they need the network, so they run only with
   `ITS_REAL_TOOLS=1`, which CI's `real-tools` job sets. With it set, a missing tool is a failure, not a skip.
9. **Names requirements.** A test that proves a release requirement carries its ID in its name or docstring
   (for example `test_r5_vitest_report_is_read`), so each requirement traces to its tests.

The older test files in `tests/` are grouped by phase. Leave them as they are and put new tests under
`tests/unit/` and `tests/integration/`.

## Running the checks locally

```bash
pip install -e '.[dev]'

pytest tests/unit tests/integration            # fast: the layers this standard adds
pytest -n auto --cov --cov-report=json:coverage.json
PYTHONPATH=tools python -m its_quality.diffcov --base origin/main --fail-under 95 \
    --include src/idea_to_scaffold --include tools/its_quality --exclude src/idea_to_scaffold/templates
PYTHONPATH=tools python -m its_quality.diffmut --base origin/main \
    --include src/idea_to_scaffold --include tools/its_quality --exclude src/idea_to_scaffold/templates
mypy
```

`diffcov` and `diffmut` compare the working tree, committed or not, with the point where the branch left `--base`,
and count untracked files as wholly new. `diffmut` never writes your working tree: it copies the repository (without
`.git`, caches and build output) once per job, writes each mutant into a copy and runs the tests there, one copy per
CPU by default (`--jobs`). Before it starts, it checks that the copies import the mutated packages from themselves
and that the tests pass unmutated.

A mark looks like this, on the line it covers:

```python
arcs = ", ".join(f"{a}->{'exit' if b < 0 else b}"  # mutation: ok, no arc ends at line 0, so < 1 is the same
```

Hypothesis runs 100 examples per property locally and 300 in CI (`HYPOTHESIS_PROFILE=ci`).
