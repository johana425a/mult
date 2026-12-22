import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import ToastViewport from "@/components/common/ToastViewport";
import { notify } from "@/lib/notifications";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("leads to what the notice is about, and stays long enough to be used", () => {
  vi.useFakeTimers();
  render(<ToastViewport />);
  act(() =>
    notify('Saved to "Enzymes"', {
      tone: "success",
      link: { label: "View", href: "/notebooks/n1?record=r1" },
    }),
  );
  act(() => void vi.advanceTimersByTime(7000));
  const link = screen.getByRole("link", { name: "View" });
  expect(link.getAttribute("href")).toBe("/notebooks/n1?record=r1");
  link.addEventListener("click", (event) => event.preventDefault());
  fireEvent.click(link);
  expect(screen.queryByText(/Saved to/)).toBeNull();
});
