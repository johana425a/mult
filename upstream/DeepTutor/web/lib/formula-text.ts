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
  perp: "⊥", angle: "∠", triangle: "△", therefore: "∴", because: "∵", quad: " ", qquad: " ",
};
/** Commands that only say how something looks. */
const LOOKS =
  /^(?:left|right|[bB]igg?[lrm]?|displaystyle|textstyle|scriptstyle|limits|nolimits|rm|bf|it|mathstrut|hspace|vspace)$/;
/** Commands whose second argument stands under their first. */
const FRACTION = /^[cdt]?frac$/;

const RAISED = new Map([..."0123456789+-−=()ni"].map((sign, at) => [sign, [..."⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿⁱ"][at]]));
const LOWERED = new Map([..."0123456789+-−=()"].map((sign, at) => [sign, [..."₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎"][at]]));

const small = (text: string, signs: Map<string, string>) =>
  text && [...text].every((sign) => signs.has(sign))
    ? [...text].map((sign) => signs.get(sign)).join("")
    : null;

/** "2+" → "²⁺"; null when a sign has no small form. */
export const raised = (text: string) => small(text, RAISED);
export const lowered = (text: string) => small(text, LOWERED);

const together = (text: string) =>
  /[\s+\-−·×/=<>]/.test(text) && !/^\([^()]*\)$/.test(text) ? `(${text})` : text;

class Reader {
  private at = 0;
  constructor(private readonly source: string) {}

  /** Up to *end*, or to the last character. */
  text(end = ""): string {
    let out = "";
    while (this.at < this.source.length) {
      const sign = this.source[this.at];
      if (sign === "\\") {
        out += this.command();
        continue;
      }
      this.at += 1;
      if (sign === end) return out;
      if (sign === "{") out += this.text("}");
      else if (sign === "}") continue;
      else if (sign === "^" || sign === "_") out += this.script(sign);
      else if (sign === "'") out += "′";
      else out += sign === "&" || sign === "~" ? " " : sign;
    }
    return out;
  }

  private argument(): string {
    this.blanks();
    if (this.source[this.at] === "\\") return this.command();
    if (this.source[this.at] !== "{") return this.source[this.at++] ?? "";
    this.at += 1;
    return this.text("}").trim();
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

  private script(sign: string): string {
    const text = this.argument();
    if (sign === "_") return lowered(text) ?? text;
    if (/^[°′*†‡]*$/.test(text)) return text;
    return raised(text) ?? `^${together(text)}`;
  }

  private blanks() {
    while (this.source[this.at] === " ") this.at += 1;
  }

  private command(): string {
    const spaced = /^\s?$/.test(this.source[this.at - 1] ?? "");
    this.at += 1;
    const name = this.source.slice(this.at).match(/^[A-Za-z]+/)?.[0];
    if (!name) {
      const sign = this.source[this.at++] ?? "";
      return sign === "\\" || /[,;: ]/.test(sign) ? " " : sign === "!" ? "" : sign;
    }
    this.at += name.length;
    // "\Delta G" is one name and "mol\cdot L" one unit: there the blank only
    // ends the command. In "a \cdot b" it stands on both sides.
    if (name in LETTERS || (name in SIGNS && !spaced)) this.blanks();
    if (name in LETTERS) return LETTERS[name];
    if (name in SIGNS) return SIGNS[name];
    if (LOOKS.test(name)) {
      this.blanks();
      if (/^(?:left|right)$/.test(name) && this.source[this.at] === ".") this.at += 1;
      if (/space$/.test(name)) this.raw();
      return "";
    }
    if (FRACTION.test(name)) {
      const above = this.argument();
      return `${together(above)}/${together(this.argument())}`;
    }
    if (name === "sqrt") {
      const root = this.source[this.at] === "[" ? this.raw("[", "]") : "";
      return `${root ? (raised(root) ?? root) : ""}√${together(this.argument())}`;
    }
    if (name === "ce" || name === "pu") return chemistry(this.raw());
    if (/^x(?:right|left)arrow$/.test(name)) {
      const below = this.source[this.at] === "[" ? this.raw("[", "]") : "";
      const above = [this.argument(), below].filter(Boolean).join("，");
      return name === "xrightarrow" ? ` —${above}→ ` : ` ←${above}— `;
    }
    if (name === "begin" || name === "end") {
      this.raw();
      return " ";
    }
    // "\text{…}", "\mathrm{…}", "\overline{…}": the words; "\ln", "\max": the name.
    return this.source[this.at] === "{" ? this.argument() : name;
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
