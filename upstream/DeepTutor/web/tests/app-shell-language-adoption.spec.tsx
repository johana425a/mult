import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { AppShellProvider, useAppShell } from "@/context/AppShellContext";
import {
  LANGUAGE_STORAGE_KEY,
  RESPONSE_LANGUAGE_STORAGE_KEY,
} from "@/context/app-shell-storage";
import { apiFetch } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  apiFetch: vi.fn(),
  apiUrl: (path: string) => path,
}));

function LanguageProbe() {
  const { language, languageReady } = useAppShell();
  return <output data-testid="language" data-ready={languageReady}>{language}</output>;
}

beforeEach(() => {
  localStorage.clear();
  vi.mocked(apiFetch).mockReset();
  vi.mocked(apiFetch).mockResolvedValue({
    ok: true,
    json: async () => ({ language: "zh", response_language: "fr" }),
  } as Response);
});

afterEach(() => cleanup());

it("adopts Chinese UI and French output preferences from the server on a new browser", async () => {
  render(<AppShellProvider><LanguageProbe /></AppShellProvider>);

  await waitFor(() => {
    expect(screen.getByTestId("language")).toHaveTextContent("zh");
    expect(screen.getByTestId("language")).toHaveAttribute("data-ready", "true");
  });
  expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("zh");
  expect(localStorage.getItem(RESPONSE_LANGUAGE_STORAGE_KEY)).toBe("fr");
});

it("keeps a browser's Chinese UI choice while adopting its missing output preference", async () => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "zh");
  vi.mocked(apiFetch).mockResolvedValue({
    ok: true,
    json: async () => ({ language: "en", response_language: "uk" }),
  } as Response);
  render(<AppShellProvider><LanguageProbe /></AppShellProvider>);

  await waitFor(() => {
    expect(screen.getByTestId("language")).toHaveTextContent("zh");
    expect(screen.getByTestId("language")).toHaveAttribute("data-ready", "true");
  });
  expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("zh");
  expect(localStorage.getItem(RESPONSE_LANGUAGE_STORAGE_KEY)).toBe("uk");
});

it.each([
  ["follows a reply language that changed on the server", "zh", "zh"],
  ["keeps its own when the server's settings are for another interface", "en", "en"],
])("%s", async (_name, serverLanguage, expected) => {
  localStorage.setItem(LANGUAGE_STORAGE_KEY, "zh");
  localStorage.setItem(RESPONSE_LANGUAGE_STORAGE_KEY, "en");
  vi.mocked(apiFetch).mockResolvedValue({
    ok: true,
    json: async () => ({ language: serverLanguage, response_language: "zh" }),
  } as Response);
  render(<AppShellProvider><LanguageProbe /></AppShellProvider>);

  expect(screen.getByTestId("language")).toHaveTextContent("zh");
  await waitFor(() => {
    expect(apiFetch).toHaveBeenCalled();
    expect(localStorage.getItem(RESPONSE_LANGUAGE_STORAGE_KEY)).toBe(expected);
  });
  expect(localStorage.getItem(LANGUAGE_STORAGE_KEY)).toBe("zh");
});
