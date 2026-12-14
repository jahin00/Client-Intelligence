import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import LifecycleActions from "./LifecycleActions";

describe("LifecycleActions", () => {
  it("renders only server-allowed transitions", () => {
    render(
      <LifecycleActions projectId="p1" allowed={["qualified", "rejected"]} onChanged={vi.fn()} />,
    );
    expect(screen.getByText("→ qualified")).toBeTruthy();
    expect(screen.getByText("→ rejected")).toBeTruthy();
    expect(screen.queryByText("→ sent")).toBeNull();
    expect(screen.queryByText("Mark lost…")).toBeNull();
  });

  it("lost requires a reason in the modal", () => {
    render(
      <LifecycleActions projectId="p1" allowed={["sent", "lost"]} onChanged={vi.fn()} />,
    );
    fireEvent.click(screen.getByText("Mark lost…"));
    const submit = screen.getByRole("button", { name: "Mark lost" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason"), {
      target: { value: "Client chose a cheaper vendor" },
    });
    expect(submit.disabled).toBe(false);
  });

  it("terminal stage shows no buttons", () => {
    render(<LifecycleActions projectId="p1" allowed={[]} onChanged={vi.fn()} />);
    expect(screen.getByText(/Terminal stage/)).toBeTruthy();
  });
});
