import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";

import { App, version } from "../src/App";

test("the app renders its heading and version", () => {
  render(<App />);
  expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("It works");
  expect(screen.getByText(`Version ${version}`)).toBeInTheDocument();
});
