import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import DiagnosticReporter from "@/components/common/DiagnosticReporter";

it("the report button is a small mark in the corner that still has its name", () => {
  render(<DiagnosticReporter />);
  const button = screen.getByRole("button", { name: "Report issue" });
  // It lies over every page, so at rest it takes one line of the margin.
  expect(button.className).toContain("bottom-1 right-1");
  expect(button.className).toContain("h-6");
  expect(button).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(button);
  expect(button).toHaveAttribute("aria-expanded", "true");
});
