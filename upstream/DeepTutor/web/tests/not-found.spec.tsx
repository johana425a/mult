import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";

import NotFound from "@/app/not-found";
import { initI18n } from "@/i18n/init";

it("an unknown address explains itself and leads back", () => {
  initI18n("zh");
  render(<NotFound />);
  expect(screen.getByRole("heading")).toHaveTextContent("这个页面不存在。");
  expect(screen.getByRole("link", { name: "返回主页" })).toHaveAttribute("href", "/chat");
});
