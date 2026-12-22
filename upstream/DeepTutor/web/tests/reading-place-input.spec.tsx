import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { PlaceInput } from "@/components/reading/PlaceInput";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});

function open() {
  const onGo = vi.fn();
  render(<PlaceInput label="Page 3 / 120" current={3} total={120} onGo={onGo} />);
  fireEvent.click(screen.getByRole("button", { name: "Page 3 / 120" }));
  return { onGo, field: screen.getByRole<HTMLInputElement>("textbox") };
}

describe("going to a page by its number", () => {
  it("starts with the present page and goes where Enter is pressed", () => {
    const { onGo, field } = open();
    expect(field.value).toBe("3");
    fireEvent.change(field, { target: { value: "47" } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onGo).toHaveBeenCalledExactlyOnceWith(47);
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("reads full-width digits, drops anything else and stays inside the document", () => {
    const { onGo, field } = open();
    fireEvent.change(field, { target: { value: "第９９９页" } });
    expect(field.value).toBe("999");
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onGo).toHaveBeenCalledExactlyOnceWith(120);
  });

  it.each(["", "0"])("stays where it is after %j", (value) => {
    const { onGo, field } = open();
    fireEvent.change(field, { target: { value } });
    fireEvent.keyDown(field, { key: "Enter" });
    expect(onGo).not.toHaveBeenCalled();
    expect(screen.queryByRole("textbox")).toBeNull();
  });

  it("is left by Escape or by clicking elsewhere", () => {
    const { onGo, field } = open();
    fireEvent.change(field, { target: { value: "50" } });
    fireEvent.keyDown(field, { key: "Escape" });
    expect(screen.queryByRole("textbox")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Page 3 / 120" }));
    fireEvent.blur(screen.getByRole("textbox"));
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(onGo).not.toHaveBeenCalled();
  });
});
