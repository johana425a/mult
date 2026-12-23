import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { BookModelControl } from "@/app/(workspace)/learning/books/components/BookModelControl";
import type { Book } from "@/lib/book-types";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (key: string) => key, i18n: { language: "en" } }),
}));
vi.mock("@/components/common/UnifiedModelControl", () => ({
  UnifiedModelControl: ({ disabled }: { disabled?: boolean }) => (
    <button type="button" disabled={disabled}>
      model
    </button>
  ),
}));
vi.mock("@/components/common/ResolvedModelBadge", () => ({ ResolvedModelBadge: () => null }));

const book = { id: "bk_1", status: "compiling", metadata: {}, revision: 1 } as unknown as Book;
const hint = "Pause generation before changing the model";

describe("the model of a book", () => {
  it("is held while the whole book is being written", () => {
    render(<BookModelControl book={book} onUpdated={vi.fn()} />);
    expect(screen.getByRole("button", { name: "model" })).toBeDisabled();
    expect(screen.getByText(hint)).toBeInTheDocument();
  });

  it("can be changed between two chapters that wait to be opened", () => {
    render(<BookModelControl book={book} onDemand onUpdated={vi.fn()} />);
    expect(screen.getByRole("button", { name: "model" })).toBeEnabled();
    expect(screen.queryByText(hint)).toBeNull();
  });
});
