const LINK = /!?\[((?:\\.|[^\]\\])*)\]\([^()\s]*\)/g;
const EMPHASIS = /(\*{1,3}|~~|`+)(?=\S)(.+?)(?<=\S)\1/g;
const ESCAPED = /\\([!-/:-@[-`{-~])/g;

/** The words that one line of Markdown shows: no addresses of links, no emphasis, no escapes. */
export function markdownWords(line: string): string {
  // An escaped sign stands outside of the text until the others are gone.
  const hidden: string[] = [];
  let words = line.replace(LINK, "$1").replace(ESCAPED, (_match, sign: string) => {
    hidden.push(sign);
    return "\uE000";
  });
  for (let depth = 0; depth < 3; depth += 1) words = words.replace(EMPHASIS, "$2");
  return words.replace(/\uE000/g, () => hidden.shift() ?? "").trim();
}
