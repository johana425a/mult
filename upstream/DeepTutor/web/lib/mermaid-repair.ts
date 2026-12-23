/**
 * Mermaid as models write it, in the form Mermaid can read (ADR 0045).
 *
 * The labels of a study diagram are full of brackets, "酶(ES)复合物" or
 * "底物浓度 [S]", and Mermaid ends a label at the first bracket it sees: the
 * whole diagram fails on one of them. The words of the diagram are right, only
 * their quoting is not, so the quoting is put right here instead of showing the
 * learner source code.
 *
 * `prepareMermaid` runs before every render and changes only what Mermaid would
 * accept and then draw with words missing or with mark-up and formulas written
 * out. `repairMermaid` runs once a render has failed, so it can never spoil a
 * diagram that works.
 */

import { lowered, raised, withFormulasAsText } from "@/lib/formula-text";

const DIAGRAM_START =
  /^(?:graph|flowchart(?:-elk)?|sequenceDiagram|classDiagram(?:-v2)?|stateDiagram(?:-v2)?|erDiagram|gantt|mindmap|pie|journey|gitGraph|timeline|quadrantChart|requirementDiagram|sankey(?:-beta)?|xychart(?:-beta)?|block(?:-beta)?|packet(?:-beta)?|architecture(?:-beta)?|radar(?:-beta)?|treemap(?:-beta)?|kanban|zenuml|C4\w+)(?=[\s:;{]|$)/;

/** The diagram without a code fence around it or a sentence in front of it. */
function diagramOnly(source: string): string {
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const start = lines.findIndex((line) => DIAGRAM_START.test(line.trim()));
  if (start < 0) return source;
  // A front matter block or an %%{init}%% line belongs to the diagram.
  let first = start;
  while (first > 0 && /^\s*%%/.test(lines[first - 1])) first -= 1;
  if (first > 0 && lines[first - 1].trim() === "---") {
    const open = lines.slice(0, first - 1).findLastIndex((l) => l.trim() === "---");
    if (open >= 0) first = open;
  }
  const end = lines.findIndex((line, i) => i > start && /^\s*```/.test(line));
  return lines.slice(first, end < 0 ? undefined : end).join("\n");
}

/** The word the diagram starts with, without the number of its version. */
function kindOf(source: string): string {
  for (const line of source.split("\n")) {
    const match = line.trim().match(DIAGRAM_START);
    if (match) return match[0].replace(/-(?:v2|beta|elk)$/, "");
  }
  return "";
}

// ── The words of a label ─────────────────────────────────────────────────────

/** A "<" in front of a letter that opens no mark-up and no "<<choice>>". */
const SMALLER_THAN =
  /(?<!<)<(?!\/?(?:br|b|i|u|s|p|a|em|strong|sub|sup|span|div|font|code|small|big|mark|del|ul|ol|li|hr|img)(?:\s[^<>]*)?\/?>)(?=[A-Za-z/])/g;

/**
 * "[S]<Km 时，v 与 [S] 成正比" was drawn as "[S]": Mermaid takes "<K" for the
 * start of a tag and drops the rest. On an arrow it writes "<sup>2+</sup>" out.
 */
const wholeWords = (source: string) =>
  source
    .replace(
      /<(su[bp])>([^<>\n]*)<\/\1>/g,
      (tag, kind: string, text: string) => (kind === "sup" ? raised(text) : lowered(text)) ?? tag,
    )
    .replace(/\|[^|\n]*\|/g, (label) => label.replace(/<\/?su[bp]>/g, ""))
    .replace(SMALLER_THAN, "#lt;");

// ── Mind maps ───────────────────────────────────────────────────────────────

const BRACKET_CODES: Record<string, string> = {
  "(": "#40;",
  ")": "#41;",
  "[": "#91;",
  "]": "#93;",
  "{": "#123;",
  "}": "#125;",
};

const plainBrackets = (text: string) =>
  text.replace(/[()[\]{}]/g, (bracket) => BRACKET_CODES[bracket]);

/** `root((…))`, `n1[…]`, `node_2(…)`: a name in front of a shape, not words. */
const NODE_NAME = /^(?:root|[A-Za-z]|(?:[a-z_]+|[A-Z])[_-]?\d+|[a-z]{2,}[A-Z]\w*)$/;
/** Round brackets are also ordinary punctuation: "kcat(催化常数)" is all words. */
const NAME_BEFORE_A_BOX = /^[a-z][a-z_-]{2,}$/;
const MINDMAP_SHAPES: [string, string][] = [
  ["((", "))"],
  ["{{", "}}"],
  ["))", "(("],
  [")", "("],
  ["(", ")"],
  ["[", "]"],
];

function mindmapNode(text: string): string {
  if (!/[()[\]{}]/.test(text) || text.startsWith("::")) return text;
  const at = text.search(/[()[\]{}]/);
  const name = text.slice(0, at);
  const rest = text.slice(at);
  if (!name || NODE_NAME.test(name) || NAME_BEFORE_A_BOX.test(name)) {
    for (const [open, close] of MINDMAP_SHAPES) {
      if (
        rest.startsWith(open) &&
        (open !== "(" || !name || NODE_NAME.test(name)) &&
        rest.endsWith(close) &&
        rest.length > open.length + close.length
      ) {
        const label = rest.slice(open.length, -close.length);
        if (/^".*"$/.test(label)) return text;
        // "[S] + [E]" starts and ends with a bracket and is no shape.
        if (balanced(label)) return name + open + plainBrackets(label) + close;
      }
    }
  }
  return plainBrackets(text);
}

/** Mermaid drops the words in front of a bracket: "Km (米氏常数)" lost "Km". */
function mindmapWithWholeText(source: string): string {
  const lines = source.split("\n");
  const start = lines.findIndex((line) => /^\s*mindmap\b/.test(line));
  let root = -1;
  let shift = 0;
  return lines
    .map((line, index) => {
      if (index <= start || !line.trim() || /^\s*%%/.test(line)) return line;
      const indent = line.length - line.trimStart().length;
      if (root < 0) root = indent;
      // Only one node may stand at the left edge; the others belong to it.
      else if (indent <= root) shift = root - indent + 2;
      return " ".repeat(indent + shift) + mindmapNode(line.trim());
    })
    .join("\n");
}

function balanced(text: string): boolean {
  const open: string[] = [];
  const pairs: Record<string, string> = { ")": "(", "]": "[", "}": "{" };
  for (const character of text) {
    if ("([{".includes(character)) open.push(character);
    else if (pairs[character] && open.pop() !== pairs[character]) return false;
  }
  return open.length === 0;
}

// ── Flowcharts ──────────────────────────────────────────────────────────────

/** Words the flowchart grammar keeps for itself; as a node they stop it. */
const RESERVED = new Set([
  "end",
  "graph",
  "flowchart",
  "subgraph",
  "class",
  "classdef",
  "style",
  "linkstyle",
  "click",
  "call",
  "href",
  "default",
  "interpolate",
  "direction",
]);
/**
 * Letters and digits Mermaid takes in the name of a node. It stops at "CO₂",
 * "复合体Ⅱ" and "①": such a node keeps its words as the label and gets another
 * name.
 */
const PLAIN = "A-Za-z0-9_\\u0391-\\u03c9\\u3400-\\u4db5\\u4e00-\\u9fcc";
const PLAIN_NAME = new RegExp(`^[${PLAIN}]+(?:[-.][${PLAIN}]+)*$`);
const NODE_SHAPES: [string, string][] = [
  ["(((", ")))"],
  ["((", "))"],
  ["([", "])"],
  ["[[", "]]"],
  ["[(", ")]"],
  ["{{", "}}"],
  ["[/", "/]"],
  ["[/", "\\]"],
  ["[\\", "\\]"],
  ["[\\", "/]"],
  ["(", ")"],
  ["[", "]"],
  ["{", "}"],
  [">", "]"],
];
const LINK = /^\s*(?:<|[ox](?=--|==|-\.))?(?:--+[->xo]|==+[=>xo]|-\.+-[>xo]?|~~~+)/;
const LINK_WITH_TEXT =
  /^\s*((?:<|[ox](?=--|==|-\.))?(?:--|==|-\.))\s*([^\s\->=.].*?)\s*(--+[->xo]|==+[=>xo]|\.+-[>xo]?)/;
const AFTER_NODE = /^\s*(?:$|[;；&,，、]|:::|%%|<?(?:--|-\.|==|~~~|->)|[→⟶➜⇒]|[ox](?:--|==|-\.))/;

const quoted = (label: string) => {
  const text = label.trim();
  if (/^"[^"]*"$/.test(text)) return text;
  const inner = /^".*"$/s.test(text) ? text.slice(1, -1) : text;
  return `"${inner.replace(/"/g, "#quot;")}"`;
};

class Flowchart {
  /** The words a node was named by → the name it has in the repaired source. */
  private names = new Map<string, string>();

  repaired(source: string): string {
    return source
      .split("\n")
      .flatMap((line) => {
        // "graph TD A-->B": the first statement needs a line of its own.
        const head = line.match(
          /^(\s*(?:graph|flowchart(?:-elk)?)(?:\s+(?:TB|TD|BT|RL|LR))?)\s*;?\s+(\S.*)$/,
        );
        return head && !/^(?:(?:TB|TD|BT|RL|LR)\s*;?$|[[({]|<?(?:--|-\.|==))/.test(head[2])
          ? [head[1], head[2]]
          : [line];
      })
      .map((line) => this.line(line))
      .join("\n");
  }

  private line(line: string): string {
    const text = line.trim();
    const indent = line.slice(0, line.length - line.trimStart().length);
    if (!text || text.startsWith("%%") || DIAGRAM_START.test(text)) {
      if (!/^(?:graph|flowchart)\s*(?:[[({]|--|==|-\.)/.test(text)) return line;
    }
    if (/^end\s*[;；]?$/.test(text)) return `${indent}end`;
    if (/^(?:accTitle|accDescr|direction\s+(?:TB|TD|BT|RL|LR)\s*;?$)/.test(text))
      return line;
    const group = text.match(/^subgraph\s+(.+?)\s*[;；]?$/);
    if (group && !LINK.test(group[1])) return `${indent}subgraph ${this.title(group[1])}`;
    if (/^(?:style|class|classDef|linkStyle|click)\s+[^\s[({=-]/.test(text))
      return indent + this.reference(text);
    const statement = this.statement(text);
    return statement === null ? line : indent + statement;
  }

  /** `细胞质(胞浆)` → `sg1["细胞质(胞浆)"]`, so that edges can still name it. */
  private title(text: string): string {
    const named = text.match(/^([^\s[\]"]+)\s*\[(.*)\]$/s);
    if (named) return `${this.name(named[1], false)}[${quoted(named[2])}]`;
    if (/^"[^"]*"$/.test(text) || PLAIN_NAME.test(text))
      return RESERVED.has(text.toLowerCase()) ? `${this.name(text, false)}["${text}"]` : text;
    const inner = text.replace(/^"(.*)"$/, "$1");
    return `${this.name(inner, false)}[${quoted(inner)}]`;
  }

  /** A line that colours nodes: their new names, and no bracket in a colour. */
  private reference(text: string): string {
    const [word, targets = "", ...rest] = text.split(/\s+/);
    const names = /^(?:style|class|click)$/.test(word)
      ? targets
          .split(",")
          .map((name) => this.names.get(name) ?? name)
          .join(",")
      : targets;
    const tail = rest
      .join(" ")
      .replace(/rgba?\(([^)]*)\)/gi, (_match, parts: string) => hexColour(parts))
        .replace(/\w+\([^)]*\)/g, "none");
    return [word, names, tail].filter(Boolean).join(" ");
  }

  private name(raw: string, asLabel: boolean): string {
    const text = raw.trim();
    if (PLAIN_NAME.test(text) && !RESERVED.has(text.toLowerCase())) return text;
    let name = this.names.get(text);
    const first = name === undefined;
    if (name === undefined) {
      name = `node_${this.names.size + 1}`;
      this.names.set(text, name);
    }
    // Without a label of its own the node shows the words it was named by.
    return asLabel && first ? `${name}[${quoted(text)}]` : name;
  }

  private statement(text: string): string | null {
    let rest = text;
    let out = "";
    for (;;) {
      const node = this.node(rest);
      if (!node) return null;
      out += node.text;
      rest = node.rest;
      if (/^\s*(?:[;；]\s*)?(?:%%.*)?$/.test(rest)) return out;
      const list = rest.match(/^\s*[&,，、]\s*/);
      if (list) {
        out += " & ";
        rest = rest.slice(list[0].length);
        continue;
      }
      const next = rest.match(/^\s*[;；]\s*/);
      if (next) {
        out += "\n";
        rest = rest.slice(next[0].length);
        continue;
      }
      const link = this.link(rest);
      if (!link) return null;
      out += link.text;
      rest = link.rest;
    }
  }

  private node(source: string): { text: string; rest: string } | null {
    const text = source.trimStart();
    const name = text.match(
      /^(?:(?!\s*(?:<?(?:--|-\.|==|~~~|->)|[→⟶➜⇒]|\s[ox](?:--|==|-\.)|:::|%%))[^[\](){}<>|&;；"@,，、])+/u,
    );
    if (!name && !/^[[({]/.test(text)) return null;
    const raw = name ? name[0] : "";
    const after = text.slice(raw.length);
    if (after.startsWith("@{")) return null;
    for (const [open, close] of NODE_SHAPES) {
      if (!after.startsWith(open)) continue;
      const end = this.closing(after, open, close);
      if (end < 0) continue;
      const label = after.slice(open.length, end);
      if (!label.trim()) return null;
      if (open === "(" && /\s$/.test(raw) && !/^[\w-]+$/.test(raw.trim())) {
        // "酶 (E)" is what the node is called, not a node "酶" labelled "E".
        const rest = after.slice(end + close.length);
        return this.classed(this.name(raw + after.slice(0, end + close.length), true), rest);
      }
      const id = raw.trim() ? this.name(raw, false) : this.name(label, false);
      return this.classed(
        `${id}${open}${quoted(label)}${close}`,
        after.slice(end + close.length),
      );
    }
    if (!raw.trim()) return null;
    return this.classed(this.name(raw, true), after);
  }

  private classed(text: string, rest: string) {
    const suffix = rest.match(/^:::[\w-]+/);
    return suffix
      ? { text: text + suffix[0], rest: rest.slice(suffix[0].length) }
      : { text, rest };
  }

  /** Where the label really ends: the bracket that something can follow. */
  private closing(text: string, open: string, close: string): number {
    if (text[open.length] === '"') {
      const end = text.indexOf(`"${close}`, open.length + 1);
      if (end > 0) return end + 1;
    }
    let first = -1;
    for (
      let at = text.indexOf(close, open.length);
      at >= 0;
      at = text.indexOf(close, at + 1)
    ) {
      if (!AFTER_NODE.test(text.slice(at + close.length))) continue;
      const label = text.slice(open.length, at);
      if (balanced(label)) return at;
      // "a) 底物" is a label with one bracket; "a]:x --> B[b" is two nodes.
      if (first < 0 && !/--|==|-\.|~~~/.test(label)) first = at;
    }
    return first;
  }

  private link(source: string): { text: string; rest: string } | null {
    const loose = source.match(/^\s*(?:->|[→⟶➜⇒])(?!\|)/);
    const plain = source.match(LINK);
    if (loose || plain) {
      const arrow = loose ? "-->" : plain![0].trim();
      let rest = source.slice((loose ?? plain!)[0].length);
      const label = rest.match(/^\s*\|(.*?)\|>?/);
      if (label) rest = rest.slice(label[0].length);
      return {
        text: ` ${arrow}${label ? `|${quoted(label[1] || " ")}|` : ""} `,
        rest,
      };
    }
    const worded = source.match(LINK_WITH_TEXT);
    if (!worded) return null;
    return {
      text: ` ${worded[1]} ${quoted(worded[2])} ${worded[3]} `,
      rest: source.slice(worded[0].length),
    };
  }
}

function hexColour(parts: string): string {
  const channels = parts.split(/[\s,/]+/).filter(Boolean).slice(0, 3).map(Number);
  if (channels.length < 3 || channels.some((value) => !Number.isFinite(value))) return "none";
  return `#${channels
    .map((value) => Math.max(0, Math.min(255, Math.round(value))).toString(16).padStart(2, "0"))
    .join("")}`;
}

// ── The other kinds ─────────────────────────────────────────────────────────

/** A semicolon ends a statement, also in the middle of a message. */
const sequenceLine = (line: string) =>
  line.replace(/^([^:]*:)(.*)$/, (_match, head: string, message: string) => {
    const kept = message.replace(/#(\w+);/g, "\u0000$1\u0001").replace(/;(?=.*\S)/g, "#59;");
    return head + kept.replace(/\u0000(\w+)\u0001/g, "#$1;");
  });

/** `6-磷酸葡萄糖 --> 果糖-6-磷酸`: a state may not have a hyphen in its name. */
function statesByTheirWords(source: string): string {
  const names = new Map<string, string>();
  const name = (raw: string) => {
    const text = raw.trim().replace(/^"(.*)"$/, "$1");
    if (text === "[*]" || (PLAIN_NAME.test(text) && !/[-.]/.test(text))) return text;
    if (!names.has(text)) names.set(text, `state_${names.size + 1}`);
    return names.get(text)!;
  };
  const lines = source.split("\n").map((line) => {
    const step = line.match(/^(\s*)(.+?)\s*-->\s*([^:：]+?)\s*(?:[:：]\s*(.*))?$/);
    if (step) {
      const [, indent, from, to, why] = step;
      return `${indent}${name(from)} --> ${name(to)}${why ? `: ${why}` : ""}`;
    }
    const words = line.match(/^(\s*)([^:：\s"][^:："]*?)\s*[:：]\s*(.+)$/);
    if (words && names.has(words[2])) return `${words[1]}${names.get(words[2])} : ${words[3]}`;
    return line;
  });
  const start = lines.findIndex((line) => DIAGRAM_START.test(line.trim()));
  const told = [...names].map(([text, short]) => `  state "${text.replace(/"/g, "'")}" as ${short}`);
  return [...lines.slice(0, start + 1), ...told, ...lines.slice(start + 1)].join("\n");
}

const pieLine = (line: string) => {
  const row = line.match(/^(\s*)"?([^":：]+?)"?\s*[:：]\s*([\d.]+)\s*[%％]?\s*$/);
  return row ? `${row[1]}"${row[2]}" : ${row[3]}` : line;
};

/** Axis texts and point names may only be Latin letters unless quoted. */
const quadrantLine = (line: string) => {
  const quote = (text: string) =>
    /^".*"$/.test(text.trim()) ? text.trim() : `"${text.trim().replace(/"/g, "'")}"`;
  const axis = line.match(/^(\s*[xy]-axis\s+)(.+?)(?:\s*--+>\s*(.+))?$/);
  if (axis) return axis[1] + quote(axis[2]) + (axis[3] ? ` --> ${quote(axis[3])}` : "");
  const area = line.match(/^(\s*quadrant-[1-4]\s+)(.+)$/);
  if (area) return area[1] + quote(area[2]);
  const point = line.match(/^(\s*)([^:]+?)\s*[:：]\s*(\[[\d.,\s]+\].*)$/);
  return point ? `${point[1]}${quote(point[2])}: ${point[3]}` : line;
};

const byLine = (source: string, change: (line: string) => string) =>
  source
    .split("\n")
    .map((line) => (DIAGRAM_START.test(line.trim()) ? line : change(line)))
    .join("\n");

export function prepareMermaid(source: string): string {
  const diagram = withFormulasAsText(diagramOnly(source));
  switch (kindOf(diagram)) {
    case "graph":
    case "flowchart":
    case "stateDiagram":
      return wholeWords(diagram);
    case "mindmap":
      return wholeWords(mindmapWithWholeText(diagram));
    default:
      return diagram;
  }
}

export function repairMermaid(source: string): string {
  const diagram = withFormulasAsText(diagramOnly(source));
  switch (kindOf(diagram)) {
    case "graph":
    case "flowchart":
      return wholeWords(new Flowchart().repaired(diagram));
    case "mindmap":
      return wholeWords(mindmapWithWholeText(diagram));
    case "sequenceDiagram":
      return byLine(diagram, sequenceLine);
    case "stateDiagram":
      return wholeWords(statesByTheirWords(diagram));
    case "pie":
      return byLine(diagram, pieLine);
    case "quadrantChart":
      return byLine(diagram, quadrantLine);
    default:
      return diagram;
  }
}
