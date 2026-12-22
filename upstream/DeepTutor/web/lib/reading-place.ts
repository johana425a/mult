type Translate = (key: string, values?: Record<string, unknown>) => string;

/** A unit's place in its material, "Slide 3", said the way the language says it. */
export function unitPlace(t: Translate, unit: string, n: number): string {
  if (unit === "slide") return t("Slide {{n}}", { n });
  if (unit === "chapter") return t("Chapter {{n}}", { n });
  if (unit === "page") return t("Page {{page}}", { page: n });
  return t("Section {{n}}", { n });
}
