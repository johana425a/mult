"""Names, titles and suggested questions show formulas, not their source."""

from __future__ import annotations

import pytest

from deeptutor.book.models import Chapter, Page
from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule
from deeptutor.services import chat_hints, mastery_hints, reading_hints
from deeptutor.services.session._turn_runtime_shared import _sanitize_session_title
from deeptutor.services.suggestions import _sanitize as read_suggestions
from deeptutor.utils.plain_math import plain_math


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
        (r"$\text{A} \xrightarrow{\text{酶}} \text{B}$", "A → B"),
        (r"$\sqrt{x^2+1}$，$\tfrac12$", "√(x²+1)，1/2"),
        (r"斜率 $\frac{K_m}{V_{\max}[S]}$，$\frac{zF}{2.303RT}$", "斜率 Km/(Vmax[S])，zF/(2.303RT)"),
        (r"$e^{-kt}$，$x_{n+1}$，$[S]_0$", "e^(-kt)，xₙ₊₁，[S]₀"),
        (r"$\overline{x}$，$\hat{y}$，$\{a, b\}$", "x̄，ŷ，{a, b}"),
        (r"$$K_m$$", "Km"),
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
