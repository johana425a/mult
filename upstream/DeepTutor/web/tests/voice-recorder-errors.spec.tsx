import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});

import { useVoiceRecorder } from "../hooks/useVoiceRecorder";
import zh from "../locales/zh/app.json";

afterEach(() => vi.unstubAllGlobals());

it.each([
  ["NotAllowedError", /may not use the microphone/],
  ["NotFoundError", /No microphone was found/],
  ["NotReadableError", /could not be started/],
])("says what to do after %s, in the learner's language", async (name, expected) => {
  vi.stubGlobal("MediaRecorder", class {});
  vi.stubGlobal("navigator", {
    mediaDevices: { getUserMedia: () => Promise.reject(new DOMException("x", name)) },
  });
  const { result } = renderHook(() => useVoiceRecorder(() => undefined));
  await act(() => result.current.start());
  expect(result.current.state).toBe("idle");
  expect(result.current.error).toMatch(expected);
  expect((zh as Record<string, string>)[result.current.error ?? ""]).toBeTruthy();
});
