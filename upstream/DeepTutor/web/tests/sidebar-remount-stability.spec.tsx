import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useLayoutEffect } from "react";
import WorkspaceSidebar from "@/components/sidebar/WorkspaceSidebar";
import { SidebarShell } from "@/components/sidebar/SidebarShell";
import { clear as clearSidebarViewState } from "@/lib/sidebar-view-state.cjs";

const fixture = vi.hoisted(() => ({
  query: "dt_workspace=a",
  collapsed: false,
  setCollapsed: vi.fn(),
  sessions: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  usePathname: () => "/chat",
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(fixture.query),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/context/AppShellContext", () => ({
  useAppShell: () => ({
    sidebarCollapsed: fixture.collapsed,
    setSidebarCollapsed: fixture.setCollapsed,
  }),
}));
vi.mock("@/components/layout/AppShell", () => ({ useSidebarDrawer: () => null }));
vi.mock("@/hooks/useDevice", () => ({ useDevice: () => ({ isMobile: false }) }));
vi.mock("@/hooks/useAuthStatus", () => ({ useAuthStatus: () => ({ learningPolicy: null }) }));
vi.mock("@/hooks/useChatWorkspaces", () => ({
  useChatWorkspaces: () => ({ workspaces: [], error: "" }),
}));
vi.mock("@/components/sidebar/VersionBadge", () => ({ VersionBadge: () => null }));
vi.mock("@/components/education/ModelConnectionChip", () => ({ ModelConnectionChip: () => null }));
vi.mock("@/components/auth/LogoutButton", () => ({ LogoutButton: () => null }));
vi.mock("@/components/auth/AdminLink", () => ({ AdminLink: () => null }));
vi.mock("@/components/auth/ProfileLink", () => ({ ProfileLink: () => null }));
vi.mock("@/features/chat/ChatStateAdapter", () => ({
  useChatStateAdapter: () => ({
    newSession: vi.fn(),
    configureSession: vi.fn(),
    cancelStreamingTurn: vi.fn(),
    selectedSessionId: null,
    sessionStatuses: {},
    sidebarRefreshToken: 0,
  }),
}));
vi.mock("@/lib/session-api", async (original) => ({
  ...(await original<typeof import("@/lib/session-api")>()),
  listAllSessions: fixture.sessions,
}));
vi.mock("@/lib/courses-api", () => ({ listCourses: async () => [] }));
vi.mock("@/lib/learning-api", () => ({ fetchMasteryTopicIndex: async () => [] }));
vi.mock("@/lib/reading-workspace-api", () => ({ fetchReadingCollectionIndex: async () => [] }));

const session = {
  id: "s1",
  session_id: "s1",
  title: "Kept conversation",
  created_at: 1,
  updated_at: 1,
  message_count: 1,
  last_message: "",
};

beforeEach(() => {
  localStorage.clear();
  clearSidebarViewState();
  fixture.query = "dt_workspace=a";
  fixture.collapsed = false;
  fixture.sessions.mockReset();
  window.history.replaceState(null, "", "/chat?dt_workspace=a");
});
afterEach(cleanup);

/** What the very first commit draws, before any effect can correct it. */
function firstCommit(read: () => unknown) {
  const seen: unknown[] = [];
  function Probe() {
    useLayoutEffect(() => {
      seen.push(read());
    }, []);
    return null;
  }
  render(
    <>
      <SidebarShell />
      <Probe />
    </>,
  );
  return seen[0];
}

it("draws the saved width and arrangement on the first commit of a remount", () => {
  localStorage.setItem("deeptutor.sidebar.width", "340");
  localStorage.setItem("deeptutor.sidebar.moreExpanded", "1");
  expect(
    firstCommit(() => [
      document.querySelector("aside")!.style.getPropertyValue("--sidebar-width"),
      document.querySelector('button[aria-expanded="true"]')?.textContent?.includes("More"),
    ]),
  ).toEqual(["340px", true]);
});

it("keeps the conversation list on screen while another workspace opens", async () => {
  fixture.sessions.mockResolvedValue([session]);
  const first = render(<WorkspaceSidebar />);
  expect(await screen.findByText("Kept conversation")).toBeInTheDocument();
  first.unmount();

  // The new tree renders for workspace b while the address bar still says a.
  let resolve!: (rows: unknown[]) => void;
  fixture.sessions.mockImplementation(() => new Promise((done) => (resolve = done)));
  fixture.query = "dt_workspace=b";
  render(<WorkspaceSidebar />);
  expect(screen.getByText("Kept conversation")).toBeInTheDocument();
  window.history.replaceState(null, "", "/chat?dt_workspace=b");
  await act(async () => resolve([session, { ...session, id: "s2", session_id: "s2", title: "Arrived later" }]));
  await waitFor(() => expect(screen.getByText("Arrived later")).toBeInTheDocument());
  expect(screen.getByText("Kept conversation")).toBeInTheDocument();
});

it("moves the column only after the toggle, never because it was mounted", () => {
  const view = render(<SidebarShell />);
  expect(view.container.querySelector("[data-toggled]")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }));
  expect(fixture.setCollapsed).toHaveBeenCalledWith(true);
  fixture.collapsed = true;
  view.rerender(<SidebarShell />);
  expect(view.container.querySelector(".ds-sidebar-pane[data-toggled]")).not.toBeNull();
  view.unmount();
  const remounted = render(<SidebarShell />);
  expect(remounted.container.querySelector("[data-toggled]")).toBeNull();
});

it("keeps every feature reachable from the collapsed rail", () => {
  fixture.collapsed = true;
  render(<SidebarShell />);
  for (const name of ["New chat", "Today", "Personalized Learning", "Learning Space", "Task Board"])
    expect(screen.getByRole("link", { name })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Learning Space" })).toHaveAttribute(
    "href",
    "/space?dt_workspace=a",
  );
});
