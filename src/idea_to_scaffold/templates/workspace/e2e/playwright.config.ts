// What runs the end-to-end tests (written by its scaffold).
//
// The tests are the held-out tests: the lead keeps them outside this repository (`its heldout add`), and `its land`
// and `its gate` copy them to a folder outside the checked tree and name it in ITS_HELD_OUT. Run by hand, the
// tests are the ones in ./tests, which this repository doesn't commit.
// A test can import any package this folder's package.json installs: from the gate's folder too, where the gate
// has node look in this folder's node_modules for what it doesn't find from there.
//
// Where the gate started the browser's container, BROWSER_HOST and BROWSER_PORT name it and the tests drive that
// browser. Playwright here is pinned to the version of that image (containers/browser): another release is refused.
//
// The gate starts the web app beside the tests (gate.app in package.yaml), at the address below: a test opens "/".
// The browser is in a container and the app is not, so the browser's requests to this machine come through the
// tests' own connection to it (exposeNetwork): the app needs no port open to the container.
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
  use: {
    baseURL: "http://127.0.0.1:5173",
    ...(BROWSER_HOST && BROWSER_PORT
      ? { connectOptions: { wsEndpoint: "ws://" + BROWSER_HOST + ":" + BROWSER_PORT + "/", exposeNetwork: "<loopback>" } }
      : {}),
  },
});
