// What runs the end-to-end tests (written by its scaffold).
//
// The tests are the held-out tests: the lead keeps them outside this repository (`its heldout add`), and `its land`
// and `its gate` copy them to a folder outside the checked tree and name it in ITS_HELD_OUT. Run by hand, the
// tests are the ones in ./tests, which this repository doesn't commit.
//
// Where the gate started the browser's container, BROWSER_HOST and BROWSER_PORT name it and the tests drive that
// browser. Playwright here is pinned to the version of that image (containers/browser): another release is refused.
import { tmpdir } from "node:os";
import { join } from "node:path";

import { defineConfig } from "@playwright/test";

const { BROWSER_HOST, BROWSER_PORT, ITS_HELD_OUT } = process.env;

export default defineConfig({
  testDir: ITS_HELD_OUT || "./tests",
  // traces and failure notes hold the tests' expected values: they stay out of the tree
  outputDir: join(tmpdir(), "its-e2e-results"),
  forbidOnly: true,
  reporter: "list",
  use: BROWSER_HOST && BROWSER_PORT ? { connectOptions: { wsEndpoint: "ws://" + BROWSER_HOST + ":" + BROWSER_PORT + "/" } } : {},
});
