"""What source code can do to Vitest and Playwright from the inside (R6), beside what it can do to node:test."""
from __future__ import annotations

import pytest

from idea_to_scaffold.tamper import js_runner_refs, runner_findings


@pytest.mark.parametrize("line, found", [
    ('import { vi } from "vitest";', "imports vitest outside a test file"),
    ("import { expect } from 'vitest';", "imports vitest outside a test file"),
    ('const { vi } = require("vitest");', "imports vitest outside a test file"),
    ('import { test } from "@playwright/test";', "imports @playwright/test outside a test file"),
    ('import { beforeEach } from "@vitest/runner";', "imports @vitest/runner outside a test file"),
    ('import { test } from "node:test";', "imports node:test outside a test file"),
    ("if (import.meta.vitest) { fast(); }", "checks whether it runs under a test (import.meta.vitest)"),
    ("const under = import . meta . vitest !== undefined;", "checks whether it runs under a test (import.meta.vitest)"),
    ("if (process.env.VITEST) return 1;", "checks whether it runs under a test (VITEST)"),
    ("if (process.env.VITEST_WORKER_ID) return 1;", "checks whether it runs under a test (VITEST_WORKER_ID)"),
])
def test_r6_source_that_reaches_for_the_runner_is_found(line, found):
    assert found in js_runner_refs(line + "\n", "src/app.ts")
    assert found not in js_runner_refs(line + "\n", "tests/app.test.ts", test=True)


@pytest.mark.parametrize("line", [
    'import { defineConfig } from "vitest/config";',
    'import helper from "vitest-helper";',
    'import x from "./vitest";',
    'const name = "vitest";',
    "// import { vi } from 'vitest';",
    "const meta = import.meta.url;",
    "const vitestish = importXmeta.vitest;",
    "const playwright = 1;",
    'import { chromium } from "playwright";',
])
def test_r6_source_that_only_mentions_the_runner_is_not(line):
    assert js_runner_refs(line + "\n", "src/app.ts") == set()


@pytest.mark.parametrize("change, module", [
    ('import { expect } from "vitest";\nexpect.toBe = () => {};\n', "vitest"),
    ('import { expect } from "vitest";\nObject.assign(expect, { soft: () => {} });\n', "vitest"),
    ('import * as v from "vitest";\nv["expect"] = () => ({ toBe() {} });\n', "vitest"),
    ('import { expect as e } from "@playwright/test";\ne.poll = () => {};\n', "@playwright/test"),
    ('const { expect } = require("vitest");\nReflect.set(expect, "x", 1);\n', "vitest"),
])
def test_r6_changing_what_the_tests_assert_with_is_found_in_a_test_file_too(change, module):
    assert f"changes {module}, which the tests assert with" in js_runner_refs(change, "tests/a.test.ts", test=True)
    assert f"changes {module}, which the tests assert with" in js_runner_refs(change, "src/a.ts")


def test_r6_a_test_that_uses_vitest_as_meant_is_clean():
    text = ('import { expect, test, vi } from "vitest";\n\nvi.mock("../src/clock.js");\n'
            'expect.extend({ toBeEven: (n) => ({ pass: n % 2 === 0, message: () => "odd" }) });\n'
            'test("a", () => {\n  const x = { expect: 1 };\n  expect(x.expect === 1).toBe(true);\n});\n')
    assert js_runner_refs(text, "tests/a.test.ts", test=True) == set()


def test_r6_vitest_loaded_by_a_written_name_through_import_is_found_in_source():
    found = js_runner_refs('const v = await import("vitest");\n', "src/app.ts")
    assert "imports vitest outside a test file" in found
    assert any(ref.startswith("loads a module by a computed name") for ref in found)


def test_r6_only_what_the_branch_adds_is_a_finding():
    before = 'import { vi } from "vitest";\n'
    assert runner_findings("src/app.ts", before, before + "export const x = 1;\n") == []
    [finding] = runner_findings("src/app.ts", "export const x = 1;\n", before)
    assert finding["kind"] == "runner_tampering" and finding["lines"] == ["imports vitest outside a test file"]
    assert finding["message"].startswith("src/app.ts imports vitest outside a test file: ")
