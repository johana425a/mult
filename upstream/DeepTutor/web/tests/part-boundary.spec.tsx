import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { redirect } from "next/navigation";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import PageFault from "@/components/common/PageFault";
import { initI18n } from "@/i18n/init";
import { subscribeFaults } from "@/lib/page-fault";
import { PartBoundary } from "@/shared/ui/PartBoundary";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
initI18n("en");

let host: HTMLDivElement;
let root: Root;
let serviceUp: boolean;
const reload = vi.fn();

beforeEach(() => {
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host, { onCaughtError: () => undefined });
  serviceUp = true;
  sessionStorage.clear();
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: serviceUp ? 200 : 503 })));
  vi.spyOn(window, "location", "get").mockReturnValue({
    ...window.location,
    pathname: `/space/${Math.random()}`,
    reload,
  } as Location);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  reload.mockClear();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const draw = (node: ReactNode) => act(async () => root.render(node));
const press = (name: string) =>
  act(async () => {
    [...host.querySelectorAll("button")].find(button => button.textContent === name)!.click();
  });

let broken: Error | null;
function Card({ says = "card" }: { says?: string }) {
  if (broken) throw broken;
  return <p>{says}</p>;
}
const missingScript = Object.assign(new Error("Loading chunk 12 failed."), { name: "ChunkLoadError" });

it("leaves one calm line in the place of the part, and nothing else changes", async () => {
  broken = new TypeError("undefined is not iterable");
  await draw(
    <main>
      <PartBoundary part="quiz"><Card /></PartBoundary>
      <p>message box</p>
    </main>,
  );
  expect(host.textContent).toContain("This part could not be shown.");
  expect(host.textContent).toContain("message box");
  expect(host.textContent).not.toContain("iterable");
  broken = null;
  await press("Try again");
  expect(host.textContent).toContain("card");
});

it("draws the part again when what it shows has changed", async () => {
  broken = new Error("half a formula");
  const card = (says: string) => (
    <PartBoundary part="text" content={says} fallback={<p>plain {says}</p>}><Card says={says} /></PartBoundary>
  );
  await draw(card("one"));
  expect(host.textContent).toBe("plain one");
  broken = null;
  await draw(card("one"));
  expect(host.textContent).toBe("plain one");
  await draw(card("two"));
  expect(host.textContent).toBe("two");
});

it("lets a redirect through, which is raised like an error", async () => {
  const Redirects = () => redirect("/chat");
  const caught = vi.fn();
  class Router extends PartBoundary {
    static getDerivedStateFromError(error: unknown) {
      caught(error);
      return { fault: { error } };
    }
  }
  await draw(
    <Router part="router" fallback={null}>
      <PartBoundary part="page"><Redirects /></PartBoundary>
    </Router>,
  );
  expect(caught.mock.calls[0][0].digest).toContain("NEXT_REDIRECT");
});

it("keeps what went wrong for the problem report, once per fault", async () => {
  broken = new Error("no points in the outline");
  await draw(<PartBoundary part="outline" content={1}><Card /></PartBoundary>);
  await draw(<PartBoundary part="outline" content={2}><Card /></PartBoundary>);
  const seen: string[] = [];
  subscribeFaults(fault => seen.push(fault))();
  expect(seen.filter(fault => fault === "outline: no points in the outline")).toHaveLength(1);
});

it("loads the page again for a part whose script is missing", async () => {
  broken = missingScript;
  await draw(<PartBoundary part="quiz"><Card /></PartBoundary>);
  await press("Try again");
  expect(reload).toHaveBeenCalledTimes(1);
});

it("draws a page again first, and loads it again when that did not help", async () => {
  const reset = vi.fn();
  await draw(<PageFault error={new Error("x is undefined")} reset={reset} />);
  expect(host.textContent).toContain("Your chats and learning records are not affected.");
  expect(host.textContent).not.toContain("undefined");
  await press("Try again");
  expect([reset.mock.calls.length, reload.mock.calls.length]).toEqual([1, 0]);
  await press("Try again");
  expect([reset.mock.calls.length, reload.mock.calls.length]).toEqual([1, 1]);
});

it("loads a page with a missing script again by itself, but does not loop", async () => {
  await draw(<PageFault error={missingScript} reset={vi.fn()} />);
  expect(host.textContent).toBe("Loading the page again…");
  expect(reload).toHaveBeenCalledTimes(1);
  await act(async () => root.unmount());
  root = createRoot(host);
  await draw(<PageFault error={missingScript} reset={vi.fn()} />);
  expect(reload).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain("This page could not be shown.");
});
