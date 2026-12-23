"""Names, titles and suggested questions show formulas, not their source."""

from __future__ import annotations

import pytest

from deeptutor.book.models import Chapter, Page
from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
from deeptutor.services import chat_hints, mastery_hints, reading_hints
from deeptutor.services.session._turn_runtime_shared import _sanitize_session_title
from deeptutor.services.suggestions import _sanitize as read_suggestions
from deeptutor.utils.plain_math import plain_math, written_formula


@pytest.mark.parametrize(
    ("source", "plain"),
    [
        # What the outline of a real course showed.
        ("米氏方程与$K_m$、$V_{max}$的直观意义", "米氏方程与Km、Vmax的直观意义"),
        (r"米氏方程里的 \(K_m\) 和 \(V_{max}\) 怎样影响速率？", "米氏方程里的 Km 和 Vmax 怎样影响速率？"),
        (r"$K_{m,\mathrm{app}}$ 与 $V_{\max}$", "Km,app 与 Vmax"),
        (r"$K_m^{\mathrm{app}}$", "Km(app)"),
        # Ions, chemistry, energies and units.
        (r"$\mathrm{Ca}^{2+}$ 与 $Na^+$ 的转运", "Ca²⁺ 与 Na⁺ 的转运"),
        (r"$\ce{H2O2 -> H2O + O2}$", "H₂O₂ → H₂O + O₂"),
        (r"$\ce{2H+ + 2e- -> H2}$", "2H⁺ + 2e⁻ → H₂"),
        (r"$\ce{SO4^{2-}}$、$\ce{NAD+}$", "SO₄²⁻、NAD⁺"),
        (r"$\Delta G^{\circ\prime}$ 的含义", "ΔG°′ 的含义"),
        (r"$10^{-3}\ \mathrm{mol/L}$，$25\,^\circ\mathrm{C}$", "10⁻³ mol/L，25°C"),
        # Fractions, roots, reactions, scripts that have no small character.
        (r"$\frac{1}{v}$ 对 $\frac{1}{[S]}$ 作图", "1/v 对 1/[S] 作图"),
        (r"$v=\frac{V_{\max}[S]}{K_m+[S]}$", "v=Vmax[S]/(Km+[S])"),
        (r"\[E+S \rightleftharpoons ES\]", "E+S ⇌ ES"),
        (r"$\text{A} \xrightarrow{\text{酶}} \text{B}$", "A —酶→ B"),
        (r"$\sqrt{x^2+1}$，$\tfrac12$", "√(x²+1)，1/2"),
        (r"斜率 $\frac{K_m}{V_{\max}[S]}$，$\frac{zF}{2.303RT}$", "斜率 Km/(Vmax[S])，zF/(2.303RT)"),
        (r"$e^{-kt}$，$x_{n+1}$，$[S]_0$", "e^(-kt)，xₙ₊₁，[S]₀"),
        (r"$\overline{x}$，$\hat{y}$，$\{a, b\}$", "x̄，ŷ，{a, b}"),
        (r"$$K_m$$", "Km"),
        # The groups that Word's own formulas are read into.
        (r"$v=\frac{{V}_{max}[S]}{{K}_{m}+[S]}$", "v=Vmax[S]/(Km+[S])"),
        (r"${K}_{m}=\frac{{k}_{-1}+{k}_{2}}{{k}_{1}}$", "Km=(k₋₁+k₂)/k₁"),
        # Factors stay factors: 0.15 before 1/[S] is not 0.151/[S].
        (r"$\frac1v=0.15\frac1{[S]}+0.010$", "1/v=0.15·1/[S]+0.010"),
        (r"$\frac{K_m}{V_{\max}} \frac{1}{[S]}+\frac{1}{V_{\max}}$", "Km/Vmax·1/[S]+1/Vmax"),
        (r"$\frac{1}{V_{\max}}\left(1+\frac{[I]}{K_i}\right)$", "1/Vmax·(1+[I]/Ki)"),
        (r"$[S]\frac{v}{V_{\max}}$，$2\frac{1}{2}$，$\tfrac12\mathrm{O_2}$", "[S]·v/Vmax，2 1/2，1/2 O₂"),
        (r"$\frac{d}{dt}[P]$，$\frac{d[P]}{dt}=k_2[ES]$", "d/dt [P]，d[P]/dt=k₂[ES]"),
        # The logarithm of a fraction holds all of it.
        (r"$RT\ln\frac{[C][D]}{[A][B]}$", "RT ln([C][D]/([A][B]))"),
        (r"$-RT\ln K_{eq}$，$\log_{10}\frac{a}{b}$，$\ln{x}$", "-RT ln Keq，log₁₀(a/b)，ln x"),
        (r"$\lim_{x \to 0}\frac{\sin x}{x}$", "lim(x→0) (sin x)/x"),
        # A mechanism with its constants, a result in its frame, a unit without braces.
        (
            r"$E+S \underset{k_{-1}}{\overset{k_1}{\rightleftharpoons}} ES \xrightarrow{k_{cat}} E+P$",
            "E+S ⇌(k₁, k₋₁) ES —kcat→ E+P",
        ),
        (r"$\ce{A ->[己糖激酶][Mg^2+] B}$", "A —己糖激酶, Mg²⁺→ B"),
        (r"$\boxed{-52.7\ \mathrm{kJ/mol}}$，$1.00\ \mathrm L$", "-52.7 kJ/mol，1.00 L"),
        (r"$8.314\,\mathrm{J\,mol^{-1}}$，$10\,000$", "8.314 J mol⁻¹，10000"),
        (r"$\Delta G^{\ddagger}$，$\sqrt[3]{x+1}$，$\binom{n}{k}$", "ΔG‡，³√(x+1)，C(n,k)"),
        (r"$\underbrace{\frac{K_m}{V}}_{\text{斜率}}$", "Km/V (斜率)"),
        (r"$\textcolor{red}{a} \ne \color{blue} b$", "a ≠ b"),
    ],
)
def test_a_formula_is_written_the_way_a_person_types_it(source: str, plain: str) -> None:
    assert plain_math(source) == plain


@pytest.mark.parametrize(
    "text",
    [
        "costs $5 and $10",
        "US$5 和 $6",
        "变量 $HOME 与 $PATH",
        r"D:\beta\notes",
        "酶的可逆抑制",
        "$",
        "",
    ],
)
def test_text_without_a_formula_stays_as_it_is(text: str) -> None:
    assert plain_math(text) == text


@pytest.mark.parametrize(
    "tex",
    [r"\frac{a", "x_", "^", "\\", r"\ce{H2", "}}{{", r"\sqrt", r"\left", r"\xrightarrow[a", r"\ln_"]
    + [r"\begin{array}{c", "{" * 500 + "a", r"\frac{" * 300 + "a", r"\underset", r"\overset{a}"],
)
def test_an_unfinished_formula_never_fails(tex: str) -> None:
    assert "\\" not in written_formula(tex)


def test_the_plain_form_does_not_change_again() -> None:
    once = plain_math(r"$V_{max}$、$\ce{Ca^2+}$ 与 $\frac{a+b}{c}$")
    assert plain_math(once) == once


def test_an_outline_and_a_book_hold_plain_names() -> None:
    point = KnowledgePoint(
        id="k", name="由速率数据反算表观$K_m$", type=KnowledgeType.PROCEDURE, module_id="m"
    )
    module = LearningModule(
        id="m", name="抑制常数$K_i$的计算", order=0, objective="能算出 $K_i$", knowledge_points=[point]
    )
    assert (module.name, module.objective) == ("抑制常数Ki的计算", "能算出 Ki")
    assert module.knowledge_points[0].name == "由速率数据反算表观Km"
    # A course saved with the source in its names reads the same way.
    stored = module.model_dump()
    stored["name"] = "抑制常数$K_i$的计算"
    assert LearningModule.model_validate(stored).name == "抑制常数Ki的计算"
    assert Chapter(title="$K_m$ 的意义").title == "Km 的意义"
    assert Page(learning_objectives=["读出 $V_{max}$"]).learning_objectives == ["读出 Vmax"]


def test_titles_and_suggested_questions_are_plain() -> None:
    assert _sanitize_session_title("**表观 $K_m$ 的计算**") == "表观 Km 的计算"
    question = r"\(K_m\) 和 \(V_{max}\) 分别怎样影响反应速率？"
    plain = "Km 和 Vmax 分别怎样影响反应速率？"
    assert mastery_hints._sanitize(question, "zh") == plain
    assert reading_hints._sanitize(question, "zh") == plain
    assert chat_hints._sanitize(question, "zh") == plain
    (line,) = read_suggestions(
        '[{"label": "$K_m$ 与 $K_d$ 的区别", "prompt": "$K_m$ 和 $K_d$ 有什么区别？"}]', "zh"
    )
    assert (line.label, line.prompt) == ("Km 与 Kd 的区别", "Km 和 Kd 有什么区别？")
