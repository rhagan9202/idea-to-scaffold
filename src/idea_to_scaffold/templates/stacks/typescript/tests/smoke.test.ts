import { expect, test } from "vitest";

import { version } from "../src/index.js";

test("the package loads", () => {
  expect(typeof version).toBe("string");
});
