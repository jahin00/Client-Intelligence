import { describe, expect, it } from "vitest";
import { diffLines, diffSummary } from "./diff";
import { plainError } from "../api";

describe("diffLines", () => {
  it("marks added and removed lines", () => {
    const lines = diffLines("# Proposal\nPrice 100\nTerms", "# Proposal\nPrice 120\nTerms\nValid 30 days");
    expect(diffSummary(lines)).toEqual({ added: 2, removed: 1 });
    expect(lines.find((l) => l.kind === "removed")?.text).toBe("Price 100");
  });

  it("identical text has no changes", () => {
    expect(diffSummary(diffLines("a\nb", "a\nb"))).toEqual({ added: 0, removed: 0 });
  });
});

describe("plainError", () => {
  it("extracts the message from a 409 gate body", () => {
    const e = new Error(JSON.stringify({
      message: "Cannot move from 'lead' to 'sent'. Allowed next stages: qualified, rejected.",
      allowed_transitions: ["qualified", "rejected"],
    }));
    expect(plainError(e)).toContain("Cannot move from 'lead' to 'sent'");
  });

  it("passes plain text through", () => {
    expect(plainError(new Error("Proposal is not approved."))).toBe("Proposal is not approved.");
  });
});
