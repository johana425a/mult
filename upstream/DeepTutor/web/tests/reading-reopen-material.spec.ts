import { beforeEach, expect, it, vi } from "vitest";

const apiFetch = vi.fn();
vi.mock("@/lib/api", async (original) => ({
  ...(await original<typeof import("@/lib/api")>()),
  apiFetch: (...args: unknown[]) => apiFetch(...args),
}));

import { openMaterialForReading } from "@/lib/reading-workspace-api";

const group = (id: string, updated_at: number, ...materials: string[]) => ({
  workspace_id: id, title: id, updated_at,
  tabs: materials.map((material_id) => ({ material: { material_id } })),
});
const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
const created = () => apiFetch.mock.calls.filter(([, init]) => init?.method === "POST");

beforeEach(() => apiFetch.mockReset());

function serve(list: () => Response) {
  apiFetch.mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === "POST" ? reply({ workspace: group("new", 9, "m1") }) : list());
}

it("opens a file again where the learner read it last", async () => {
  serve(() => reply({ workspaces: [group("older", 1, "m1"), group("last", 5, "m1"), group("course", 8, "m1", "m2")] }));
  expect((await openMaterialForReading({ material_id: "m1", title: "讲义" })).workspace_id).toBe("last");
  expect(created()).toHaveLength(0);
});

it("starts a group for a file that has none of its own, also when the list cannot be read", async () => {
  serve(() => reply({ workspaces: [group("course", 8, "m1", "m2")] }));
  expect((await openMaterialForReading({ material_id: "m1", title: "讲义" })).workspace_id).toBe("new");
  serve(() => reply({ detail: "busy" }, 500));
  expect((await openMaterialForReading({ material_id: "m1", title: "讲义" })).workspace_id).toBe("new");
  expect(created()).toHaveLength(2);
});
