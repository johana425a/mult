import { writePages } from "@/lib/page-list";

type Translate = (key: string, values?: Record<string, unknown>) => string;

/** A unit's place in its material, "Slide 3", said the way the language says it. */
export function unitPlace(t: Translate, unit: string, n: number): string {
  if (unit === "slide") return t("Slide {{n}}", { n });
  if (unit === "chapter") return t("Chapter {{n}}", { n });
  if (unit === "page") return t("Page {{page}}", { page: n });
  return t("Section {{n}}", { n });
}

/** Several of them in one: "Pages 3–5, 8". */
export function unitPlaces(t: Translate, unit: string, numbers: readonly number[]): string {
  if (numbers.length === 1) return unitPlace(t, unit, numbers[0]);
  const n = writePages(numbers, t("source list separator"));
  if (unit === "slide") return t("Slides {{n}}", { n });
  if (unit === "chapter") return t("Chapters {{n}}", { n });
  if (unit === "page") return t("Pages {{n}}", { n });
  return t("Sections {{n}}", { n });
}
