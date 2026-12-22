import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

vi.mock("react-i18next", () => {
  const t = (key: string) => key;
  return { useTranslation: () => ({ t }) };
});

vi.mock("@/lib/api", () => ({ apiUrl: (path: string) => path, apiFetch: vi.fn() }));

import { apiFetch } from "@/lib/api";
import { useVoiceRecorder } from "../hooks/useVoiceRecorder";
import zh from "../locales/zh/app.json";

const words = zh as Record<string, string>;
const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

beforeEach(() => {
  vi.mocked(apiFetch).mockReset().mockImplementation(async () => answer({ problem: null }));
});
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

/** A recorder that has one clip ready as soon as it is stopped. */
function stubRecorder() {
  class Recorder {
    state = "inactive";
    mimeType = "audio/webm;codecs=opus";
    ondataavailable?: (event: { data: Blob }) => void;
    onstop?: () => Promise<void>;
    start() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({ data: new Blob(["clip"]) });
      void this.onstop?.();
    }
  }
  const getUserMedia = vi.fn(async () => ({ getTracks: () => [] }));
  vi.stubGlobal("MediaRecorder", Recorder);
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  return getUserMedia;
}

it("names a missing model before the learner has spoken", async () => {
  const microphone = stubRecorder();
  const problem = "No active STT model is configured. Set it in Settings > Voice.";
  vi.mocked(apiFetch).mockImplementation(async () => answer({ problem }));
  const { result } = renderHook(() => useVoiceRecorder(() => undefined));
  await act(() => result.current.start());
  expect(result.current.error).toBe(problem);
  expect(words[problem]).toMatch(/还没有设置语音识别模型/);
  expect(microphone).not.toHaveBeenCalled();
});

it.each([
  [{ detail: "Could not connect to the speech provider. Check the provider URL and network connection." }, 502],
  [{ text: "  " }, 200],
])("says why a recording gave no text (%o)", async (body, status) => {
  stubRecorder();
  const heard = vi.fn();
  vi.mocked(apiFetch).mockImplementation(async (url) =>
    String(url).endsWith("/ready") ? answer({ problem: null }) : answer(body, status),
  );
  const { result } = renderHook(() => useVoiceRecorder(heard));
  await act(() => result.current.start());
  expect(result.current.state).toBe("recording");
  await act(async () => result.current.stop());
  await vi.waitFor(() => expect(result.current.state).toBe("idle"));
  expect(words[result.current.error ?? ""]).toBeTruthy();
  expect(heard).not.toHaveBeenCalled();
});
