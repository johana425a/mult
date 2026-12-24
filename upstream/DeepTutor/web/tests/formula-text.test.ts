import assert from "node:assert/strict";
import test from "node:test";

import { formulaText, withFormulasAsText } from "../lib/formula-text";

test("a formula reads like a label written by hand", () => {
  const written: [string, string][] = [
    ["K_m", "Km"],
    ["V_{max}", "Vmax"],
    ["V_{\\text{max}}", "Vmax"],
    ["k_{\\mathrm{cat}}/K_m", "kcat/Km"],
    ["v = \\frac{V_{max}[S]}{K_m + [S]}", "v = Vmax[S]/(Km + [S])"],
    ["\\frac{1}{v} = \\frac{K_m}{V_{max}} \\cdot \\frac{1}{[S]} + \\frac{1}{V_{max}}", "1/v = Km/Vmax · 1/[S] + 1/Vmax"],
    ["\\Delta G^{\\circ\\prime} = -30.5\\,\\text{kJ/mol}", "ΔG°′ = -30.5 kJ/mol"],
    ["\\Delta G < 0", "ΔG < 0"],
    ["E + S \\rightleftharpoons ES \\xrightarrow{k_2} E + P", "E + S ⇌ ES —k₂→ E + P"],
    ["10^{-3}\\,mol\\cdot L^{-1}", "10⁻³ mol·L⁻¹"],
    ["e^{-kt}", "e^(-kt)"],
    ["[S]_0", "[S]₀"],
    ["\\left(1 + \\frac{[I]}{K_i}\\right)", "(1 + [I]/Ki)"],
    ["\\sqrt{x^2 + y^2}", "√(x² + y²)"],
    ["\\sqrt[3]{x}", "³√x"],
    ["\\alpha\\text{-酮戊二酸}", "α-酮戊二酸"],
    ["\\ce{H2O}", "H₂O"],
    ["\\ce{SO4^2-}", "SO₄²⁻"],
    ["\\ce{2H2 + O2 -> 2H2O}", "2H₂ + O₂ → 2H₂O"],
    ["\\ce{CO2 + H2O <=> H2CO3}", "CO₂ + H₂O ⇌ H₂CO₃"],
    ["\\ce{A ->[酶] B}", "A —酶→ B"],
    ["\\ln x \\leq 5\\%", "ln x ≤ 5%"],
    ["\\begin{aligned} a &= b \\\\ c &= d \\end{aligned}", "a = b c = d"],
    ["f'(x)", "f′(x)"],
    // Factors stay factors: 0.15 before 1/[S] is not 0.151/[S].
    ["\\frac1v=0.15\\frac1{[S]}+0.010", "1/v=0.15·1/[S]+0.010"],
    ["\\frac{K_m}{V_{\\max}} \\frac{1}{[S]}+\\frac{1}{V_{\\max}}", "Km/Vmax·1/[S]+1/Vmax"],
    ["\\frac{1}{V}\\left(1+\\frac{[I]}{K_i}\\right)", "1/V·(1+[I]/Ki)"],
    ["\\frac{K_m}{V_{\\max}[S]}", "Km/(Vmax[S])"],
    ["2\\frac{1}{2}", "2 1/2"],
    ["\\frac{d}{dt}[P]", "d/dt [P]"],
    // A name keeps its word, and the logarithm of a fraction holds all of it.
    ["\\ln{x} + \\alpha + \\beta", "ln x + α + β"],
    ["-RT\\ln\\frac{[A]}{[B]}", "-RT ln([A]/[B])"],
    ["\\log_{10}\\frac{a}{b}", "log₁₀(a/b)"],
    ["\\lim_{x \\to 0} f", "lim(x→0) f"],
    ["K_m^{\\mathrm{app}} = 1.00\\ \\mathrm L", "Km(app) = 1.00 L"],
    ["\\boxed{x=1}", "x=1"],
    ["\\frac{RTs}\n{D(1-\\bar v\\rho)}", "RTs/(D(1-v̄ρ))"],
    ["\\Delta G_{\\mathrm{H^+}}", "ΔG_(H⁺)"],
    ["E+S \\underset{k_{-1}}{\\overset{k_1}{\\rightleftharpoons}} ES", "E+S ⇌(k₁, k₋₁) ES"],
    ["v=\\frac{{V}_{max}[S]}{{K}_{m}+[S]}", "v=Vmax[S]/(Km+[S])"],
  ];
  for (const [latex, text] of written) assert.equal(formulaText(latex), text);
});

test("an unfinished or unknown formula never fails", () => {
  for (const latex of ["\\frac{a", "x_", "^", "\\", "\\ce{H2", "}}{{", "\\unknown{x}", "\\sqrt", "{".repeat(500)])
    assert.equal(typeof formulaText(latex), "string");
  assert.equal(formulaText("\\unknown{x}"), "x");
});

test("a backslash that JSON took is put back", () => {
  const label = JSON.parse('"$\\frac{1}{v}$ 对 $a \\times b$、$\\beta$"') as string;
  assert.ok(!label.includes("\\"));
  assert.equal(withFormulasAsText(label), "1/v 对 a × b、β");
});

test("only formulas in a line change", () => {
  assert.equal(withFormulasAsText("$K_m$ 越小，亲和力越大"), "Km 越小，亲和力越大");
  assert.equal(withFormulasAsText("$$x^2$$ 与 \\(K_m\\) 和 \\[y_1\\]"), "x² 与 Km 和 y₁");
  assert.equal(withFormulasAsText("当 $[S] \\ll K_m$ 时 $v$ 与 $[S]$ 成正比"), "当 [S] ≪ Km 时 v 与 [S] 成正比");
  assert.equal(withFormulasAsText("\\ce{CO2} 固定"), "CO₂ 固定");
  for (const plain of ["$5 和 $10", "从 $5 涨到 $10", "价格 $5", "US$ 与 A$ 的比", "a_b_c", "50% 的 S^2"])
    assert.equal(withFormulasAsText(plain), plain);
});
