import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, it, vi } from "vitest";
import GivenNameField from "@/components/space/GivenNameField";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key }),
}));

function Field() {
  const [name, setName] = useState("");
  return <GivenNameField value={name} onChange={setName} placeholder="" />;
}

it("leaves the text of an input method alone until it is Chinese", () => {
  render(<Field />);
  const box = screen.getByRole("textbox") as HTMLInputElement;
  const type = (value: string, isComposing: boolean) => {
    const event = createEvent.input(box, { target: { value } });
    Object.defineProperty(event, "isComposing", { value: isComposing });
    fireEvent(box, event);
  };
  fireEvent.compositionStart(box);
  type("sheng'hua", true);
  expect(box.value).toBe("sheng'hua");
  expect(box).toHaveAttribute("aria-invalid", "false");
  type("生化", true);
  fireEvent.compositionEnd(box);
  expect(box.value).toBe("生化");
  type("生化 Professor!", false);
  expect(box.value).toBe("生化-professor");
});

it("says so when a name is too long", () => {
  render(<Field />);
  const box = screen.getByRole("textbox");
  fireEvent.change(box, { target: { value: "教".repeat(65) } });
  expect(box).toHaveAttribute("aria-invalid", "true");
});
