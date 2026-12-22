"""Drawings as models really send them (ADR 0045).

A drawing used to be lost for one unescaped "&", a missing chart label or a
page without the word "reset", and the learner got an error instead of it.
"""
import asyncio
import json

import pytest

from deeptutor.agents.visualize import capability as visualize
from deeptutor.agents.visualize.agents import analysis_agent, code_generator_agent, review_agent
from deeptutor.agents.visualize.agents.review_agent import _repaired
from deeptutor.agents.visualize.models import ReviewResult, VisualizationAnalysis
from deeptutor.agents.visualize.pipeline import VisualizePipeline
from deeptutor.agents.visualize.settling import code_of, settled
from deeptutor.agents.visualize.utils import validate_visualization
from deeptutor.core.context import UnifiedContext
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.visualizers.loop_capability import VisualizationLoopCapability
from deeptutor.visualizers.protocol import (
    REQUESTED_VISUALIZER_KEY,
    VISUALIZATION_RESULT_KEY,
    VISUALIZE_BY_TEXT_KEY,
    VISUALIZE_MODE_KEY,
)
from deeptutor.visualizers.tool import SubmitVisualizationTool

SVG = '<svg viewBox="0 0 100 50"><text x="5" y="20">酶 & 底物</text></svg>'
CHART = '{"type":"bar","data":{"labels":["a"],"datasets":[{"data":[1]}]}}'
PAGE = (
    '<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width"></head>'
    '<body><button aria-label="开始">开始</button>{more}<script>1</script></body></html>'
)

# ── What can be put right without asking the model again ─────────────────────


@pytest.mark.parametrize(
    "sent, expected",
    [
        (SVG, "酶 &amp; 底物"),
        ('<svg viewBox="0 0 1 1"><text>[S] < Km&nbsp;&alpha;</text></svg>', "[S] &lt; Km\u00a0α"),
        ('<svg width="640" height="400px"><text>x</text></svg>', 'viewBox="0 0 640 400"'),
        ('<svg viewbox="0 0 1 1"><text>a<br>b</text></svg>', 'viewBox="0 0 1 1"'),
        ('<svg viewBox="0 0 1 1"><use xlink:href="#a"/></svg>', "xmlns:xlink="),
        ("图如下：\n```xml\n" + SVG + "\n```\n请看。", "酶 &amp; 底物"),
        ("```svg\n" + SVG + "```", "酶 &amp; 底物"),
    ],
)
def test_svg_that_only_needs_its_markup_put_right(sent, expected):
    code = settled(sent, "svg")
    assert validate_visualization(code, "svg") == (True, "")
    assert expected in code


@pytest.mark.parametrize(
    "sent",
    [
        CHART,
        "```json\n" + CHART + "\n```",
        "{type:'bar', data:{labels:['a',], datasets:[{data:[1],}]}} // 说明",
        "const config = {type:'bar', data:{labels:['a'], datasets:[{data:[1]}]}};\nnew Chart(ctx, config);",
        '{"config":' + CHART + "}",
        '{"type":"Bar","data":{"datasets":[{"data":{"a":"1"}}]}}',
        "{type:'bar', data:{labels:['a'], datasets:[{data:[1]}]}, options:{plugins:{tooltip:"
        "{callbacks:{label:(c) => { return c.raw + '}'; }}}, legend:{}}}}",
    ],
)
def test_every_way_to_write_one_chart_gives_the_same_chart(sent):
    chart = json.loads(settled(sent, "chartjs"))
    assert chart["type"] == "bar"
    assert chart["data"]["labels"] == ["a"]
    assert [row["data"] for row in chart["data"]["datasets"]] == [[1]]
    assert "undefined" not in json.dumps(chart) and "callbacks" not in json.dumps(chart)
    # Without a name the legend would read "undefined".
    assert chart["data"]["datasets"][0]["label"]


def test_what_breaks_chart_js_in_the_page_is_taken_out():
    chart = json.loads(settled(json.dumps({
        "type": "horizontalBar",
        "plugins": ["ChartDataLabels"],
        "data": {"datasets": [{"label": "v", "data": ["12%", "1,200", None]}]},
        "options": {"scales": {"x": {"type": "time", "time": {"unit": "day"},
                                     "ticks": {"callback": "function(v){return v}"}}}},
    }), "chartjs"))
    assert "plugins" not in chart
    assert chart["type"] == "bar" and chart["options"]["indexAxis"] == "y"
    assert chart["options"]["scales"]["x"] == {"type": "category", "ticks": {}}
    assert chart["data"]["datasets"][0]["data"] == [12, 1200, None]
    # Chart.js draws nothing for values without places on the axis.
    assert chart["data"]["labels"] == ["1", "2", "3"]


def test_half_a_drawing_is_not_shown_as_a_whole_one():
    for code, kind in [
        ('{"type":"bar","data":{"datasets":[{"data":[1,2', "chartjs"),
        ('<svg viewBox="0 0 1 1"><text>a', "svg"),
        ("<!DOCTYPE html><html><body><script>var a = 1;", "html"),
    ]:
        assert not validate_visualization(settled(code, kind), kind)[0]


def test_a_drawing_that_is_right_stays_as_it_is():
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><text>a</text></svg>'
    page = PAGE.replace("{more}", "")
    mermaid = "%%{init: {}}%%\ngraph TD\n  A-->B"
    for code, kind in [(svg, "svg"), (page, "html"), (mermaid, "mermaid")]:
        assert settled(code, kind) == code
    assert code_of("---\ntitle: a\n---\ngraph TD\nA-->B", "mermaid").startswith("---")


def test_a_mind_map_gets_one_root_and_a_page_its_frame():
    assert settled("mindmap\n  酶\n  类型\n    水解酶", "mindmap") == (
        "mindmap\n  酶\n    类型\n      水解酶"
    )
    page = settled("<div>酶</div><script>1</script>", "html")
    assert page.startswith("<!DOCTYPE html>") and 'name="viewport"' in page


# ── The brief and the repair ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw, kind",
    [
        ({}, "svg"),
        ({"render_type": "Chart.js", "description": None, "visual_elements": "轴\n曲线"}, "chartjs"),
        ({"render_type": "flowchart", "data_description": ["a", {"text": "b"}]}, "mermaid"),
        ({"render_type": "SVG", "visual_elements": [{"label": "轴"}, None, 3]}, "svg"),
    ],
)
def test_the_brief_never_ends_a_drawing(raw, kind):
    analysis = VisualizationAnalysis.model_validate(raw)
    assert analysis.render_type == kind
    assert all(isinstance(item, str) for item in analysis.visual_elements)


def test_the_repair_may_answer_with_a_code_block():
    broken = "<svg><text>"
    assert "viewBox" in _repaired("```svg\n" + SVG + "\n```", "svg", broken).optimized_code
    assert _repaired(json.dumps({"optimized_code": json.loads(CHART)}), "chartjs", broken).changed
    assert _repaired("我修不好。", "svg", broken).optimized_code == broken


def pipeline_with(monkeypatch, analysis, codes, repairs=()):
    pipeline = VisualizePipeline.__new__(VisualizePipeline)
    codes, repairs, asked = list(codes), list(repairs), []

    async def run_analysis(**kwargs):
        return VisualizationAnalysis.model_validate(analysis)

    async def run_code_generation(**kwargs):
        asked.append(kwargs["history_context"])
        return codes.pop(0)

    async def run_repair(**kwargs):
        asked.append(kwargs["error"])
        return ReviewResult(optimized_code=repairs.pop(0), changed=True)

    pipeline.run_analysis = run_analysis
    pipeline.run_code_generation = run_code_generation
    pipeline.run_repair = run_repair
    return pipeline, asked


def test_a_book_figure_gets_one_repair_and_a_page_is_written_again(monkeypatch):
    good = settled(SVG, "svg")
    pipeline, asked = pipeline_with(monkeypatch, {"render_type": "svg"}, ["<svg>"], [good])
    _, review = asyncio.run(pipeline.draw(user_input="酶", history_context="", render_mode="figure"))
    assert review.optimized_code == good and "well-formed" in asked[-1]

    page = PAGE.replace("{more}", "")
    cut = page[: page.index("</script>")]
    pipeline, asked = pipeline_with(monkeypatch, {"render_type": "html"}, [cut, page])
    _, review = asyncio.run(pipeline.draw(user_input="酶", history_context="章", render_mode="html"))
    assert review.optimized_code == page
    assert asked[-1].startswith("章") and "cut off" in asked[-1]

    pipeline, _ = pipeline_with(monkeypatch, {"render_type": "svg"}, ["<svg>"], ["<svg>"])
    with pytest.raises(ValueError, match="after one repair"):
        asyncio.run(pipeline.draw(user_input="酶", history_context="", render_mode="figure"))


@pytest.mark.parametrize("module", [analysis_agent, code_generator_agent, review_agent])
def test_the_agents_read_replies_leniently(module):
    """The strict parser raised for a reply that held no JSON object."""
    assert not hasattr(module, "extract_json_object")


# ── The conversation ─────────────────────────────────────────────────────────


def turn(requested="auto", **metadata):
    return UnifiedContext(
        session_id="s", user_message="画图",
        metadata={VISUALIZE_MODE_KEY: True, REQUESTED_VISUALIZER_KEY: requested, **metadata},
    )


def send(context, visualizer, payload, **more):
    return asyncio.run(SubmitVisualizationTool().execute(
        _visualize_context=context, visualizer=visualizer, payload=payload, **more
    ))


def shown(context):
    return (context.metadata.get(VISUALIZATION_RESULT_KEY) or {}).get("payload", {}).get("data")


def test_only_the_payload_is_required():
    parameters = SubmitVisualizationTool().get_definition().parameters
    assert [item.name for item in parameters if item.required] == ["visualizer", "payload"]


def test_the_name_and_the_shape_of_a_submission_may_vary():
    context = turn()
    assert send(context, "Chart.js", json.loads(CHART)).success
    assert shown(context)["type"] == "bar"
    context = turn()
    assert send(context, "", SVG, title="酶", description="看 <活性中心>").success
    # The words of the call describe the drawing to a screen reader.
    assert "<title>酶</title><desc>看 &lt;活性中心&gt;</desc>" in shown(context)
    assert not send(turn("svg"), "mermaid", "graph TD\nA-->B").success


def test_a_quality_rule_costs_one_more_round_never_the_drawing():
    context, page = turn(), PAGE.replace("{more}", "")
    first = send(context, "html", page)
    assert not first.success and "reset control" in first.content
    assert send(context, "html", page).success and shown(context) == page

    # The turn may also end before a better page comes.
    context, loop = turn(), VisualizationLoopCapability()
    send(context, "html", page)
    assert loop.finish_instruction(context, "好了。")
    assert asyncio.run(loop.settle_finish(context)) and shown(context) == page


def test_a_reset_button_in_chinese_is_a_reset_button():
    assert send(turn(), "html", PAGE.replace("{more}", '<button aria-label="x">重置</button>')).success


def test_a_drawing_in_the_answer_is_taken_from_there():
    loop = VisualizationLoopCapability()
    context = turn()
    text = "这是图：\n```mermaid\ngraph TD\n A[酶(E)] --> B\n```\n希望有用。"
    assert loop.finish_instruction(context, text) == ""
    assert shown(context).startswith("graph TD")
    assert loop.final_text_override(context, text) == ""
    # Code of another kind is no drawing, and a fixed type stays fixed.
    assert loop.finish_instruction(turn(), "```python\nprint(1)\n```")
    assert loop.finish_instruction(turn("svg"), text)


def test_a_model_without_tools_is_told_to_write_the_drawing_down():
    loop = VisualizationLoopCapability()
    for language, words in (("zh", "本轮没有工具可以调用"), ("en", "No tool can be called")):
        block = loop.system_block(turn(**{VISUALIZE_BY_TEXT_KEY: True}), language=language, prompts={})
        assert words in block.content
        assert words not in loop.system_block(turn(), language=language, prompts={}).content


@pytest.mark.parametrize("completed, said", [(True, "我来画。"), (True, ""), (False, "")])
def test_a_turn_without_a_drawing_ends_as_an_answer(monkeypatch, completed, said):
    from deeptutor.agents.chat import agentic_pipeline

    class Pipeline:
        usage = None

        def __init__(self, **kwargs):
            pass

        async def run(self, context, stream):
            return {"response": said, "completed": completed}

    monkeypatch.setattr(agentic_pipeline, "AgenticChatPipeline", Pipeline)
    monkeypatch.setattr(
        visualize.VisualizeCapability, "_tool_calling_disabled_for", staticmethod(lambda: "")
    )

    async def run():
        stream, events = StreamBus(), []
        context = turn()
        context.language = "zh"

        async def collect():
            async for event in stream.subscribe():
                events.append(event)

        reader = asyncio.create_task(collect())
        await asyncio.sleep(0)
        await visualize.VisualizeCapability().run(context, stream)
        await stream.close()
        await reader
        return events

    events = asyncio.run(run())
    kinds = [str(getattr(event.type, "value", event.type)) for event in events]
    text = "".join(e.content for e, kind in zip(events, kinds) if kind == "content")
    assert "error" not in kinds
    assert ("没有画出能显示的图" in text) is completed  # An open question is the end of its turn.
    results = [e.metadata for e, kind in zip(events, kinds) if kind == "result"]
    assert [row["response"].startswith(said) for row in results] == ([True] if completed else [])
