import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EditTopicRouteDialog } from "@/components/space/learning/EditTopicRouteDialog";
import { updateMasteryTopicMap, type MasteryTopic } from "@/lib/learning-api";

const t = (key: string) => key;
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t, i18n: { language: "en" } }),
}));
vi.mock("@/lib/learning-api", () => ({ updateMasteryTopicMap: vi.fn() }));
afterEach(cleanup);

const topic = {
  path_id: "path",
  path_revision: 1,
  metadata: { description: "" },
  map: {
    modules: [
      {
        id: "m",
        order: 0,
        name: "Algebra",
        knowledge_points: [{ id: "kp", name: "Roots", type: "concept" }],
      },
    ],
  },
} as unknown as MasteryTopic;

// ADR 0034: the tutor may change the outline while the editor is open.
it("saves against the outline it opened and says when that is out of date", async () => {
  const props = {
    onClose: vi.fn(),
    onSaved: vi.fn(),
    returnFocusRef: { current: null },
  };
  const view = render(<EditTopicRouteDialog topic={topic} {...props} />);
  fireEvent.change(screen.getByDisplayValue("Algebra"), {
    target: { value: "Quadratics" },
  });
  view.rerender(
    <EditTopicRouteDialog topic={{ ...topic, path_revision: 2 }} {...props} />,
  );
  vi.mocked(updateMasteryTopicMap).mockRejectedValue(
    new Error("Failed to update route (409): changed"),
  );
  fireEvent.click(screen.getByRole("button", { name: /save/i }));

  expect(
    await screen.findByText(/changed while this window was open/),
  ).toBeInTheDocument();
  expect(updateMasteryTopicMap).toHaveBeenCalledWith(
    "path",
    [expect.objectContaining({ name: "Quadratics" })],
    1,
  );
  expect(screen.getByDisplayValue("Quadratics")).toBeInTheDocument();
  expect(props.onSaved).not.toHaveBeenCalled();
});
