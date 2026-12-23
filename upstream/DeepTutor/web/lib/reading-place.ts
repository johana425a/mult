import { writePages } from "@/lib/page-list";

type Translate = (key: string, values?: Record<string, unknown>) => string;

/** Neighbouring places of a material, the way the service names them. */
export interface PlaceInMaterial {
  /** The material. */
  name: string;
  /** In the language of the course or the book; empty for a text without places. */
  label: string;
  /** The first and the last of them: `["page", "12"]`. */
  first: string[];
  last: string[];
}

const PAGED = ["page", "slide"];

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

/** Where it is: pages in the language of the app, anything else as the service said it. */
export function placeLabel(t: Translate, { first, last, label }: PlaceInMaterial): string {
  const [from, to] = [Number(first[1]), Number(last[1])];
  if (!PAGED.includes(first[0]) || first[0] !== last[0] || !(from <= to)) return label;
  const numbers = Array.from({ length: to - from + 1 }, (_, at) => from + at);
  return unitPlaces(t, first[0], numbers);
}

/** The page at which a viewer opens the material, where there are pages. */
export function pageOf({ first }: PlaceInMaterial): number | undefined {
  return PAGED.includes(first[0]) ? Number(first[1]) : undefined;
}

/** The heading under which it begins, in a book or a text that has no pages. */
export function headingOf({ first: [kind, name] }: PlaceInMaterial): string | undefined {
  return kind === "section" ? name : undefined;
}

/** The number of its first unit in the reading library. A section has it beside its name. */
export function unitOf({ first: [kind, name, number] }: PlaceInMaterial): number | undefined {
  const units: Record<string, string> = { page: name, slide: name, unit: name, section: number };
  return Number(units[kind]) || undefined;
}
