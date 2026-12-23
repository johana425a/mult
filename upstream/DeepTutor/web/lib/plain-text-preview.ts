/**
 * Flatten markdown to a single line of readable prose.
 *
 * This is a preview, not a renderer: fenced code, images, tables and
 * link targets carry no signal at 12 px in a 300 px card, so they are
 * dropped rather than escaped. Order matters — block constructs are
 * removed before inline ones so their markers don't survive as debris.
 */
export function plainTextPreview(markdown: string, maxLength = 160): string {
  if (!markdown) return "";
  let text = markdown;
  // Block level.
  text = text.replace(/```[\s\S]*?(?:```|$)/g, " ");
  text = text.replace(/~~~[\s\S]*?(?:~~~|$)/g, " ");
  text = text.replace(/^\s{0,3}(?:[-*_]\s*){3,}$/gm, " ");
  text = text.replace(/^\s{0,3}>+\s?/gm, "");
  text = text.replace(/^\s{0,3}#{1,6}\s+/gm, "");
  text = text.replace(/^\s{0,3}(?:[-*+]|\d+[.)])\s+/gm, "");
  // Inline.
  text = text.replace(/!\[[^\]]*\]\([^)]*\)/g, " ");
  text = text.replace(/\[([^\]]*)\]\([^)]*\)/g, "$1");
  text = text.replace(/<[^>\n]{1,120}>/g, " ");
  text = text.replace(/`([^`]*)`/g, "$1");
  text = text.replace(/(\*\*|__|~~)(.*?)\1/g, "$2");
  text = text.replace(/(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])/g, "$1");
  // Artifact / citation annotations the renderer consumes invisibly.
  text = text.replace(/\[\^[^\]]*\]/g, " ");
  text = text.replace(/\{\{[^}]*\}\}/g, " ");
  text = text.replace(/\s+/g, " ").trim();
  if (text.length <= maxLength) return text;
  return `${text.slice(0, maxLength).trimEnd()}…`;
}
