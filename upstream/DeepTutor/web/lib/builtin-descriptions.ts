/**
 * The personas and skills that come with the product describe themselves in
 * English, in the files the model reads. A learner reads the same sentence in
 * the language of the interface. What a learner wrote is shown as written, so
 * only the sentences listed here are translated.
 *
 * tests/test_builtin_descriptions.py compares this list with those files.
 */
const BUILTIN_DESCRIPTIONS = new Set([
  "Patient Socratic tutor who guides through questions instead of giving direct answers",
  "Curious study partner who thinks alongside you, challenges ideas, and explores together",
  "Rigorous research assistant focused on citations, methodology, and critical analysis",
  "Read, create, or edit Microsoft Word .docx files — extract/summarize text and tables, generate reports/letters/memos with headings, tables, images, TOC and page numbers, do find-and-replace, or apply tracked changes (redlines) and comments. Use whenever the user has a .docx or wants a Word deliverable. Not for PDF, .xlsx, .pptx, or Google Docs.",
  "Read, create, or edit Excel spreadsheets (.xlsx/.xlsm) — sheet data, formulas, styles, charts, multi-sheet workbooks — and bulk .csv/.tsv tables; use whenever a spreadsheet is the input or the deliverable (extract/analyze data, add columns/formulas/formatting/charts, clean messy tables, build from scratch), but not for Google Sheets API or Word/PDF/script outputs.",
  "Read, create, or edit PowerPoint .pptx decks — build slides from an outline, extract slide text/speaker notes, edit shapes/tables/charts, replace images, or export to PDF/images. Use whenever a .pptx (or .ppt) file is an input or output, or the user mentions a deck, slides, or a presentation.",
  "Read, extract (text/tables), create, merge/split/rotate, watermark, encrypt, fill, and render-to-image .pdf files. Use whenever the user uploads a .pdf or asks to produce, edit, or pull data out of one.",
  "Design and author DeepTutor skills (SKILL.md packages). Use when the user wants to create a new skill, improve an existing skill, or asks how skills work.",
]);

export function shownDescription(
  description: string,
  t: (key: string) => string,
): string {
  return BUILTIN_DESCRIPTIONS.has(description) ? t(description) : description;
}

/**
 * A persona is stored and sent by its name, a short English word. The three
 * that come with the product are shown by what they are.
 */
const BUILTIN_PERSONAS: Record<string, string> = {
  teacher: "Guiding teacher",
  peer: "Study companion",
  "research-assistant": "Research assistant",
};

export function shownPersonaName(
  name: string,
  t: (key: string) => string,
): string {
  return Object.hasOwn(BUILTIN_PERSONAS, name) ? t(BUILTIN_PERSONAS[name]) : name;
}

const BUILTIN_SKILL_TAGS: Record<string, string> = {
  style: "Style",
  tool: "Tool",
  office: "Office documents",
};

export function shownSkillTag(tag: string, t: (key: string) => string): string {
  return Object.hasOwn(BUILTIN_SKILL_TAGS, tag) ? t(BUILTIN_SKILL_TAGS[tag]) : tag;
}
