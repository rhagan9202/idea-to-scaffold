// Runs before every test file: the DOM matchers (toBeInTheDocument, toHaveTextContent, ...), and a clean document
// after each test so one test's components aren't in the next one's.
import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
