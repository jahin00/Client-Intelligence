import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { StatusBadge } from "./components/Status";

describe("StatusBadge", () => {
  it("shows the human-readable status", () => {
    render(<StatusBadge status="needs_review" />);
    expect(screen.getByText("needs review")).toBeTruthy();
  });
});
