## What changes

<!-- What the change does, and which requirement IDs (R1, R2, ...) it delivers. -->

## Expected behaviour

<!-- The behaviours this change adds or alters, one per line, each with the test that pins it down. -->

| Behaviour | Test | Fails without the change |
| --- | --- | --- |
|  |  | yes / no (why) |

## Testing standard ([docs/testing.md](../docs/testing.md))

- [ ] Each new test was run without the change and failed, then passed with it
- [ ] Unit tests for each new or changed function (`tests/unit/`), integration tests at each module edge (`tests/integration/`)
- [ ] At least one CLI test per behaviour a user can see
- [ ] Every new refusal, error message and exit code has a test
- [ ] Property-based tests for any new parser or mapper
- [ ] New or rewritten modules added to `[tool.mypy] files`
- [ ] Mutation survivors: none, or each one marked `# mutation: ok, <reason>` and listed here
