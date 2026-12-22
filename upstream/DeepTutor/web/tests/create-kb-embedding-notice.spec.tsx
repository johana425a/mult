import { act, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import CreateKbModal from "@/components/knowledge/CreateKbModal";

const models = vi.hoisted(() => vi.fn());

vi.mock("react-i18next", () => {
  const t = (key: string, values?: Record<string, string>) =>
    key.replace(/{{(\w+)}}/g, (_, name) => values?.[name] ?? "");
  return { useTranslation: () => ({ t, i18n: { language: "en" } }) };
});
vi.mock("@/features/knowledge/api/engines", () => ({
  getEngineModelOptions: models,
  getLightRagConfig: vi.fn().mockResolvedValue({}),
  getLightRagModelOptions: vi.fn(),
}));
vi.mock("@/hooks/useLLMOptions", () => ({
  useLLMOptions: () => ({ options: [], loading: false, error: null }),
}));

const provider = (id: string, name: string) => ({
  id,
  name,
  description: name,
  configured: true,
  requires_api_key: false,
});
const local = provider("llamaindex", "LlamaIndex");
const pdfOnly = provider("pageindex-oss", "PageIndex OSS");

function open(providers = [local, pdfOnly]) {
  const unused = vi.fn();
  render(
    <CreateKbModal
      isOpen
      onClose={unused}
      providers={providers}
      uploadPolicy={{ extensions: [".pdf"], accept: ".pdf", max_file_size_bytes: 1 }}
      onCreate={unused}
      onConnectLinkedFolder={unused}
      onConnectObsidian={unused}
      onConnectLightRagServer={unused}
      onConnectWeKnora={unused}
      onConnectMarginNote4={unused}
      onConnectIma={unused}
    />,
  );
}

beforeEach(() => models.mockReset());

it("says at the top what is missing, where to add it and what works without", async () => {
  models.mockResolvedValue({ embedding: { active: null, options: [] } });
  open();
  const notice = await screen.findByRole("status");
  expect(notice).toHaveTextContent(
    "LlamaIndex needs an embedding model, and none has been added yet.",
  );
  expect(notice).toHaveTextContent("Or choose PageIndex OSS below");
  expect(
    screen.getByRole("link", { name: "Add an embedding model" }),
  ).toHaveAttribute("href", "/settings/embedding");
  // Before the first field of the form, not after the last one.
  expect(
    notice.compareDocumentPosition(screen.getAllByRole("textbox")[0]) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
});

it("does not offer an engine that is not there", async () => {
  models.mockResolvedValue({ embedding: { active: null, options: [] } });
  open([local]);
  expect(await screen.findByRole("status")).not.toHaveTextContent("Or choose");
});

it("says nothing once a model exists", async () => {
  const model = { profile_id: "p", model_id: "m" };
  models.mockResolvedValue({
    embedding: {
      active: model,
      options: [{ ...model, label: "M", model: "m", profile_name: "P", detail: "" }],
    },
  });
  open();
  await act(async () => {});
  expect(models).toHaveBeenCalled();
  expect(screen.queryByText(/none has been added yet/)).not.toBeInTheDocument();
});
