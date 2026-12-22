import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import BlockRenderer from "@/app/(workspace)/learning/books/components/blocks/BlockRenderer";
import VisualizeConfigPanel from "@/components/visualize/VisualizeConfigPanel";
import type { Block } from "@/lib/book-types";
import { DEFAULT_VISUALIZE_CONFIG } from "@/lib/visualize-types";

const t = (key: string) => key;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t, i18n: { language: "en" } }),
}));
vi.mock("@/lib/visualizers-api", async (original) => {
  const item = (id: string, available: boolean) => ({
    id,
    display_name: id,
    description: "",
    installed: true,
    enabled: true,
    origin: "core",
    available,
  });
  return {
    ...(await original<object>()),
    listVisualizers: async () => [item("html", true), item("manim_video", false)],
  };
});
afterEach(cleanup);

// ADR 0034: a build without Manim must not offer what always ends in an error.
it("leaves drawings this build cannot render out of the list", async () => {
  render(
    <VisualizeConfigPanel
      value={DEFAULT_VISUALIZE_CONFIG}
      onChange={() => {}}
    />,
  );
  await waitFor(() =>
    expect(screen.getByRole("option", { name: "html" })).toBeTruthy(),
  );
  expect(screen.queryByRole("option", { name: "manim_video" })).toBeNull();
  expect(screen.queryByText(/manim/)).toBeNull();
});

it("leaves book blocks this build cannot make out of Change type", async () => {
  const block = {
    id: "b",
    type: "text",
    status: "ready",
    payload: { body: "x" },
    params: {},
    metadata: {},
  } as unknown as Block;
  await act(async () => {
    render(
      <BlockRenderer
        block={block}
        onChangeType={() => {}}
        unavailableTypes={["animation"]}
      />,
    );
  });
  await screen.findByText("x");
  fireEvent.click(screen.getByRole("button", { name: "Change type" }));
  expect(screen.getByRole("button", { name: "interactive" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "animation" })).toBeNull();
});
