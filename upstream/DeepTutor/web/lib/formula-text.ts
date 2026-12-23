/**
 * Formulas as plain text, for the labels of a drawing.
 *
 * Models write "$K_m$ 越小，亲和力越大" into the box of a flow chart, the axis of
 * a chart and the text of an SVG. Nothing sets formulas there, so the learner
 * read the dollar signs and the backslashes. Here they become "Km 越小，亲和力
 * 越大": what a person would write into such a label by hand.
 */

const LETTERS: Record<string, string> = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε", zeta: "ζ",
  eta: "η", theta: "θ", vartheta: "θ", iota: "ι", kappa: "κ", lambda: "λ", mu: "μ", nu: "ν",
  xi: "ξ", pi: "π", rho: "ρ", sigma: "σ", tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ",
  chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ", Lambda: "Λ", Xi: "Ξ",
  Pi: "Π", Sigma: "Σ", Phi: "Φ", Psi: "Ψ", Omega: "Ω", partial: "∂", nabla: "∇", sum: "Σ",
  prod: "Π", int: "∫", infty: "∞", ell: "ℓ", hbar: "ħ", circ: "°", degree: "°", prime: "′",
};
const SIGNS: Record<string, string> = {
  times: "×", cdot: "·", div: "÷", pm: "±", mp: "∓", leq: "≤", le: "≤", leqslant: "≤",
  geq: "≥", ge: "≥", geqslant: "≥", neq: "≠", ne: "≠", approx: "≈", sim: "~", simeq: "≃",
  equiv: "≡", propto: "∝", ll: "≪", gg: "≫", lt: "<", gt: ">", to: "→", rightarrow: "→",
  longrightarrow: "→", leftarrow: "←", longleftarrow: "←", Rightarrow: "⇒", implies: "⇒",
  Leftarrow: "⇐", Leftrightarrow: "⇔", iff: "⇔", leftrightarrow: "↔", rightleftharpoons: "⇌",
  leftrightharpoons: "⇌", uparrow: "↑", downarrow: "↓", ldots: "…", cdots: "…", dots: "…",
  in: "∈", notin: "∉", subset: "⊂", subseteq: "⊆", cup: "∪", cap: "∩", emptyset: "∅",
  forall: "∀", exists: "∃", land: "∧", lor: "∨", neg: "¬", bullet: "•", ast: "*", star: "*",
  dagger: "†", ddagger: "‡", langle: "⟨", rangle: "⟩", mid: "|", vert: "|", parallel: "∥",
  perp: "⊥", angle: "∠", triangle: "△", checkmark: "✓", therefore: "∴", because: "∵", quad: " ", qquad: " ",
};
/** Commands that only say how something looks. */
const LOOKS =
  /^(?:left|right|middle|[bB]igg?[lrm]?|(?:display|text|script)style|limits|nolimits|rm|bf|it|mathstrut|[hv]space|[hv]?phantom|color|label)$/;
/** Commands around the thing that is to be read, with or without braces. */
const WRAPS = /^(?:math[a-z]+|text[a-z]*|boldsymbol|bm|operatorname|[mh]box|boxed|vec|underline)$/;
const FUNCTIONS =
  /^(?:ln|lg|log|exp|(?:arc)?(?:sin|cos|tan)|cot|sec|csc|(?:sin|cos|tan)h|min|max|lim|sup|inf|arg|det)$/;
/** Commands whose second argument stands under their first. */
const FRACTION = /^[cdt]?frac$/;
/** A mean, an estimate: the mark belongs to the letter. */
const MARKS: Record<string, string> = {
  bar: "\u0304", overline: "\u0304", hat: "\u0302", widehat: "\u0302", tilde: "\u0303",
  widetilde: "\u0303", dot: "\u0307",
};
const ARROWS: Record<string, string> = {
  xrightarrow: "→", xleftarrow: "←", xrightleftharpoons: "⇌", xlongequal: "=",
};

const RAISED = new Map([..."0123456789+-−=()ni"].map((sign, at) => [sign, [..."⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿⁱ"][at]]));
const LOWERED = new Map([..."0123456789+-−=()"].map((sign, at) => [sign, [..."₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎"][at]]));

const small = (text: string, signs: Map<string, string>) =>
  text && [...text].every((sign) => signs.has(sign))
    ? [...text].map((sign) => signs.get(sign)).join("")
    : null;

/** "2+" → "²⁺"; null when a sign has no small form. */
export const raised = (text: string) => small(text, RAISED);
export const lowered = (text: string) => small(text, LOWERED);

/** One operand: in brackets when it holds an operator. */
function together(words: string): string {
  const text = words.trim();
  return /[\s+\-−±∓·×÷/=<>]/.test(text.slice(1)) && !/^\([^()]*\)$/.test(text) ? `(${text})` : text;
}

/** What a piece of a formula is for the next one: a fraction, words, or a factor. */
type Kind = "" | "factor" | "ratio" | "words";

/** What keeps two factors apart: 0.15 and 1/[S] must not read 0.151/[S]. */
function between(before: string, kind: Kind, piece: string, next: Kind): string {
  if (!kind || (kind !== "ratio" && next !== "ratio")) return "";
  if (kind === "words" || next === "words") return " ";
  if (next === "ratio") {
    if (/(?<![\w.,])\d+$/.test(before) && /^\d+\/\d+$/.test(piece)) return " "; // 2 1/2
  } else if (!/^[\p{L}\p{N}([{√]/u.test(piece)) return "";
  return /(?:^| )\(?[d∂]\S*\/\(?[d∂]\S+$/.test(before) ? " " : "·"; // d/dt is no factor
}

/** The enzyme on the arrow of a reaction is a part of what the reaction says. */
function onArrow(arrow: string, ...words: string[]): string {
  const held = arrow.match(/^(?:—(.+)→|←(.+)—|([⇌↔=])\((.+)\))$/);
  if (held) {
    words.unshift(held[1] ?? held[2] ?? held[4]);
    arrow = held[1] ? "→" : held[2] ? "←" : held[3];
  }
  const said = words.map((word) => word.trim()).filter(Boolean).join(", ");
  if (!said) return ` ${arrow} `;
  return arrow === "→" ? ` —${said}→ ` : arrow === "←" ? ` ←${said}— ` : ` ${arrow}(${said}) `;
}

/** Reads like `deeptutor/utils/plain_math.py`, which writes names, titles and Word files. */
class Reader {
  private at = 0;
  private made: Kind = "";
  constructor(private readonly source: string) {}

  /** Up to *end*, or to the last character. */
  text(end = ""): string {
    let out = "";
    let kind: Kind = "";
    let room = "";
    while (this.at < this.source.length) {
      const sign = this.source[this.at];
      let piece = sign;
      if (sign === "\\") {
        this.made = "";
        piece = this.command();
      } else {
        this.at += 1;
        if (sign === end) break;
        if (sign === "^" || sign === "_") {
          out += this.script(sign); // It belongs to what it stands at.
          continue;
        }
        if (sign === "{") piece = this.text("}");
        else if (sign === "}") piece = "";
        else if (sign === "'") piece = "′";
        else if (sign === "&" || sign === "~") piece = " ";
        this.made = "";
      }
      const made = this.made as Kind; // command() has changed it.
      if (!piece.trim()) {
        if (piece) room = " ";
        continue;
      }
      const apart = between(out, kind, piece, made);
      out += (room && !(apart === "·" && made === "ratio") ? " " : apart) + piece;
      room = "";
      kind = made || (/[\p{L}\p{N})\]}°′%]\s*$/u.test(piece) ? "factor" : "");
    }
    this.made = "";
    return out + room;
  }

  private argument(): string {
    this.blanks();
    const sign = this.source[this.at] ?? "";
    if (sign === "\\") return this.command();
    if (sign === "}") return ""; // The end of the group around it.
    this.at += 1;
    return sign === "{" ? this.text("}") : sign;
  }

  /** The words between the braces as they are written. */
  private raw(open = "{", close = "}"): string {
    this.blanks();
    if (this.source[this.at] !== open) return "";
    let depth = 0;
    const start = this.at + 1;
    for (; this.at < this.source.length; this.at += 1) {
      if (this.source[this.at] === open) depth += 1;
      else if (this.source[this.at] === close && (depth -= 1) === 0) break;
    }
    return this.source.slice(start, this.at++);
  }

  private option = () => (this.source[this.at] === "[" ? this.raw("[", "]") : "");

  private script(sign: string): string {
    const text = this.argument().trim();
    if (sign === "_") {
      if (/[→<>≤≥∈]/.test(text)) return `(${text.replace(/\s+/g, "")})`; // lim(x→0)
      return lowered(text) ?? (/[+\-−=⁺⁻]/.test(text) ? `_(${text})` : text);
    }
    if (/^[°′*†‡]*$/.test(text)) return text;
    if (/^\p{L}{2,}$/u.test(text)) return `(${text})`; // Km(app)
    return raised(text) ?? `^${/^(?:.|\([^()]*\))$/u.test(text) ? text : `(${text})`}`;
  }

  private blanks() {
    while (/\s/.test(this.source[this.at] ?? "")) this.at += 1;
  }

  private command(): string {
    const before = this.source[this.at - 1] ?? "";
    this.at += 1;
    const name = this.source.slice(this.at).match(/^[A-Za-z]+/)?.[0];
    if (!name) {
      const sign = this.source[this.at++] ?? "";
      return sign === "\\" || /[,;: ]/.test(sign) ? " " : sign === "!" ? "" : sign;
    }
    this.at += name.length;
    // "\Delta G" is one name and "mol\cdot L" one unit: there the blank only
    // ends the command. In "a \cdot b" it stands on both sides.
    if (name in LETTERS) {
      const goesOn = this.source.slice(this.at).match(/^\s+(?=[A-Za-z([]|\\(?:math|text))/);
      this.at += goesOn?.[0].length ?? 0;
      return LETTERS[name];
    }
    if (name in SIGNS) {
      if (before.trim()) this.blanks();
      return SIGNS[name];
    }
    if (LOOKS.test(name)) {
      this.blanks();
      if (/^(?:left|right)$/.test(name) && this.source[this.at] === ".") this.at += 1;
      if (/space$|phantom$|^(?:color|label)$/.test(name)) this.raw();
      return "";
    }
    if (FRACTION.test(name)) return this.fraction();
    if (name in MARKS) {
      const text = this.argument().trim();
      return [...text].length === 1 ? (text + MARKS[name]).normalize("NFC") : text;
    }
    if (name === "sqrt") {
      const root = this.option();
      return `${root ? (raised(root) ?? root) : ""}√${together(this.argument())}`;
    }
    if (name === "ce" || name === "pu") return chemistry(this.raw());
    if (name in ARROWS) {
      const below = new Reader(this.option()).text();
      return onArrow(ARROWS[name], this.argument(), below);
    }
    if (/^(?:over|under)set$|^stackrel$/.test(name)) {
      const words = this.argument().trim();
      const base = this.argument().trim();
      if (/^[→←⇌↔=]$|^—.+→$|^←.+—$|^[⇌↔=]\(.+\)$/.test(base)) return onArrow(base, words);
      return words ? `${base}(${words})` : base;
    }
    if (name === "underbrace" || name === "overbrace") {
      const braced = this.argument();
      this.blanks();
      if (!/[_^]/.test(this.source[this.at] ?? "")) return braced;
      this.at += 1;
      return `${braced} (${this.argument().trim()})`;
    }
    if (name === "begin" || name === "end") {
      this.raw();
      return " ";
    }
    if (FUNCTIONS.test(name)) return this.function(name, before);
    // "\text{…}", "\mathrm{…}", "\overline{…}": the words; "\checkmark": the name.
    if (name === "textcolor") this.raw();
    const words = WRAPS.test(name) || this.source[this.at] === "{" ? this.argument() : name;
    this.made = /^text|^mathrm$/.test(name) || words === name ? "words" : "";
    return words;
  }

  private fraction(): string {
    const above = together(this.argument());
    let below = together(this.argument());
    // Km/(Vmax[S]): both factors stand under the line.
    if (!below.startsWith("(") && /\d[A-Za-z]|[^(]\[|[^(]\(/.test(below)) below = `(${below})`;
    this.made = "ratio";
    return `${above}/${below}`;
  }

  /** "RT ln K": a name with room beside it; the logarithm of a fraction holds all of it. */
  private function(name: string, before: string): string {
    let said = (/[\p{L}\p{N})\]}]/u.test(before) ? " " : "") + name;
    for (let sign = this.source[this.at]; sign === "_" || sign === "^"; sign = this.source[this.at]) {
      this.at += 1;
      said += this.script(sign);
    }
    const ends = this.at;
    this.blanks();
    const next = this.source.slice(this.at, this.at + 12);
    if (/^\\[cdt]?frac(?![A-Za-z])/.test(next)) {
      const of = this.argument();
      said += name === "lim" ? ` ${of}` : `(${of})`;
    } else if (next.startsWith("{")) said += ` ${this.argument()}`;
    else if (/^\\(?!left|[bB]ig|[!,])/.test(next)) said += " ";
    else this.at = ends;
    this.made = "words";
    return said;
  }
}

/** "SO4^2-" → "SO₄²⁻", "2H2 + O2 -> 2H2O" → "2H₂ + O₂ → 2H₂O". */
function chemistry(source: string): string {
  return source
    .replace(/\^\{([^{}]*)\}|\^([\d.]*[+-]?)/g, (_all, inBraces?: string, bare?: string) => {
      const text = inBraces ?? bare ?? "";
      return raised(text) ?? text;
    })
    .replace(/_\{([^{}]*)\}/g, (_all, text: string) => lowered(text) ?? text)
    .replace(/(?<=[A-Za-z)\]])\d+/g, (digits) => lowered(digits) ?? digits)
    .replace(/\s*<=+>+\s*/g, " ⇌ ")
    .replace(/\s*->\[([^\]]*)\](?:\[[^\]]*\])?\s*/g, " —$1→ ")
    .replace(/\s*->\s*/g, " → ")
    .replace(/\\(?:text|mathrm)\{([^{}]*)\}/g, "$1")
    .trim();
}

/** In JSON "\frac" and "\times" lose their backslash to a control character. */
const LOST: [RegExp, string][] = [
  [/\f(?=[a-z])/g, "\\f"],
  [/[\b](?=[a-z])/g, "\\b"],
  [/\t(?=[a-z])/g, "\\t"],
  [/\r(?=[a-z])/g, "\\r"],
];

const asWritten = (latex: string) =>
  LOST.reduce((text, [lost, sign]) => text.replace(lost, sign), latex);

/** One formula, without its delimiters. */
export const formulaText = (latex: string) =>
  new Reader(asWritten(latex)).text().replace(/\s+/g, " ").trim();

const FORMULA =
  /\$\$([^$\n]{1,800})\$\$|\$(?![ $])((?:\\.|[^$\\\n]){1,800}?)(?<! )\$(?!\d)|\\\((.{1,800}?)\\\)|\\\[(.{1,800}?)\\\]|(\\ce\{(?:[^{}]|\{[^{}]*\}){0,400}\})/g;

/** A line of text with its formulas written out; "$5 和 $10" stays as it is. */
export const withFormulasAsText = (text: string) =>
  text.replace(
    FORMULA,
    (whole, display?: string, inline?: string, round?: string, square?: string, bare?: string) =>
      inline !== undefined && /\s/.test(inline) && !/[\\_^{]/.test(asWritten(inline))
        ? whole
        : formulaText(display ?? inline ?? round ?? square ?? bare ?? ""),
  );
