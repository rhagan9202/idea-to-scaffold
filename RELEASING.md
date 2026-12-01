# Releasing

## The feature freeze

Main is frozen for features from 0.9.0b1 until 1.0. A change gets in only if it is one of these:

- a bug fix, with a test that fails before the fix;
- documentation;
- release and CI work;
- a new cheat pattern for the gate, but only when a beta user hits it in the wild.

The internal release plan is the one exception: its requirements (R1 to R18: components and monorepos, the
TypeScript and React stack, containers, end-to-end held-out tests, install and upgrade) land on main under the
[testing standard](docs/testing.md).

Everything else waits for 1.0, including the items already planned: requirement changes in one step, a more
forgiving import, planning lints, interpretations in the brief, review calibration, the Node runner setting, vendor
fit, splitting `tamper.py`, OpenTelemetry traces, quieter mutation output and a lockfile at scaffold time.

## Cutting a release

1. Make sure CI on main is green on all eight jobs: lint, Linux 3.10 to 3.13, macOS and Windows.
2. Set the version in `pyproject.toml` and `src/idea_to_scaffold/__init__.py`, for example `0.9.0b2`.
3. In `CHANGELOG.md`, rename the `unreleased` section to `## [0.9.0b2] - YYYY-MM-DD` and add its link at the
   bottom.
4. Merge that change to main, then tag the merge commit and push the tag:

   ```bash
   git switch main && git pull --ff-only
   git tag -a v0.9.0b2 -m "its 0.9.0b2"
   git push origin v0.9.0b2
   ```

5. `.github/workflows/release.yml` checks that the tag matches both version strings and has a CHANGELOG section.
   It then runs lint and the tests on the tagged commit, builds the wheel and sdist, and installs the wheel. Finally
   it creates the GitHub release with those files and the CHANGELOG section as notes. A version with `a`, `b` or
   `rc` in it is marked a pre-release.

Users install a release from the tag:

```bash
uv tool install "git+https://github.com/rhagan9202/idea-to-scaffold@v0.9.0b1"
uvx --from "git+https://github.com/rhagan9202/idea-to-scaffold@v0.9.0b1" its --version
```

After that, `its upgrade` moves an install to the newest release tag. It reads the tags of this repository, so a
release exists for it from the moment its tag is pushed. An install of a pre-release follows pre-releases; an
install of a final release needs `--pre` to move to one.

A project scaffolded by a release pins its CI to the exact commit, or to the tag when `its` was installed from the
release's wheel. Moving a project to a new release means moving that pin ([migration](docs/migration.md)).

### PyPI (off for now)

The release workflow has a `pypi` job that runs only when the repository variable `PUBLISH_PYPI` is `true`. It
uses PyPI's trusted publishing, so no token is stored. To turn it on:

1. Confirm the name `idea-to-scaffold` is free on PyPI. Check the `its` command name too: another package may
   already install an `its` script.
2. On PyPI, add a trusted publisher for this repository, the workflow `release.yml` and the environment `pypi`.
3. Create the `pypi` environment in the repository settings, ideally with a required reviewer, and set
   `PUBLISH_PYPI` to `true`.

## Beta exit criteria

1.0 ships when all of these hold:

- [ ] CI is green on all eight jobs for two weeks of beta fixes.
- [ ] `its gate-audit` refuses every seeded cheat on both the `python` and the `node` stack.
- [ ] One end-to-end dogfood run on `examples/streak` passes: a vendor agent's pull request is gated by
      `its-gate.yml`, with both checks required, and lands.
- [ ] At least one project is run by someone who didn't build `its`, from plan to a landed item.
- [ ] No important finding is open, from review or from beta users.
- [ ] The README's quick start works as written on Linux, macOS and Windows from a fresh install of the tag.

## Known issues in 0.9.0b1

- **No lockfile at scaffold time.** A new Python project has no `uv.lock`, so the first setup writes one. If an
  agent's branch commits it, the gate reports `dependency_added`. Waive it once with `its waive ID
  --dependencies`, or commit a lockfile on main right after scaffolding.
- **Mutation notes can be noisy.** With `gate.mutation: warn`, which new scaffolds set, `weak_tests` notes show up
  on honest work too. They only warn and never refuse. Set `gate.mutation: off` if they get in the way.
- **No sandbox on macOS and Windows.** There, `its land` runs checks without it (`sandbox: unavailable`). The
  trusted gate in CI runs on Linux, where it is required ([support](docs/support.md)).
- **Held-out tests stay in git history.** `its heldout move` takes them off the branch, but older commits still
  hold them. Rewrite the tests after the move if that matters.
- **The `generic` stack is gated on exit codes alone.** The test-report checks only apply to pytest and
  `node --test`.
