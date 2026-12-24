import { render, screen, waitFor } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import PickerShell from "@/components/common/PickerShell";
import NotebookRecordPicker from "@/components/notebook/NotebookRecordPicker";
import { initI18n } from "@/i18n/init";

vi.mock("@/lib/notebook-api", async (original) => ({
  ...(await original<typeof import("@/lib/notebook-api")>()),
  listNotebooks: vi.fn(async () => []),
}));

initI18n("zh");

it("opens on the field to type in, or on the window itself", async () => {
  const { rerender } = render(
    <PickerShell open onClose={vi.fn()} ariaLabel="资料">
      <input type="checkbox" aria-label="每轮附带" />
      <button type="button">关闭</button>
    </PickerShell>,
  );
  // The hint of the first control would open over the list otherwise.
  await waitFor(() => expect(screen.getByRole("dialog")).toHaveFocus());
  rerender(<PickerShell open={false} onClose={vi.fn()} ariaLabel="资料"><i /></PickerShell>);
  rerender(
    <PickerShell open onClose={vi.fn()} ariaLabel="资料">
      <input type="checkbox" aria-label="每轮附带" />
      <input type="search" aria-label="搜索" />
    </PickerShell>,
  );
  await waitFor(() => expect(screen.getByLabelText("搜索")).toHaveFocus());
});

it("speaks the language of the window", async () => {
  render(<NotebookRecordPicker open onClose={vi.fn()} onApply={vi.fn()} />);
  expect(await screen.findByRole("button", { name: "使用所选记录（0）" })).toBeDisabled();
});
