"""Data models for the visualize pipeline."""

from __future__ import annotations

import logging
from typing import Any, Literal, get_args

from pydantic import BaseModel, Field, model_validator

from deeptutor.utils.model_replies import passage, unique, words

logger = logging.getLogger(__name__)

RenderType = Literal[
    "svg",
    "chartjs",
    "mermaid",
    "mindmap",
    "html",
    "manim_video",
    "manim_image",
]

VisualGenre = Literal[
    "",
    "flowchart",
    "structural",
    "illustrative",
    "chart",
    "stepper",
    "interactive",
    "mockup",
    "art",
]


#: DeepSteam: other names models use for the same renderers (ADR 0045).
_RENDER_NAMES = {
    "chart": "chartjs",
    "chartjs": "chartjs",
    "plot": "chartjs",
    "flowchart": "mermaid",
    "sequencediagram": "mermaid",
    "mindmap": "mindmap",
    "webpage": "html",
    "interactive": "html",
    "interactivehtml": "html",
    "manim": "manim_video",
}


def _render_type(value: Any) -> str | None:
    name = str(value or "").strip().lower()
    if name in get_args(RenderType):
        return name
    return _RENDER_NAMES.get("".join(filter(str.isalnum, name)))


class VisualizationAnalysis(BaseModel):
    """Output of the analysis stage."""

    render_type: RenderType = Field(
        description=(
            "Render output: raw SVG, a Chart.js configuration, a Mermaid "
            "diagram, a self-contained interactive HTML page, or a Manim "
            "animation (video) / storyboard image."
        ),
    )
    description: str = Field(
        default="",
        description="High-level description of what the visualization should show.",
    )
    # DeepSteam: the description is the brief for the model that draws. A book
    # printed it below the figure: "let the learner see at a glance that …".
    caption: str = Field(
        default="",
        description="What the learner reads below the figure.",
    )
    data_description: str = Field(
        default="",
        description="Description of the data or elements to be visualized.",
    )
    chart_type: str = Field(
        default="",
        description=(
            "Chart.js chart type (bar, line, pie, doughnut, radar, etc.) when render_type is chartjs, "
            "Mermaid diagram type (flowchart, sequenceDiagram, mindmap, classDiagram, stateDiagram, etc.) "
            "when render_type is mermaid, or a short interaction tag (e.g. 'interactive', 'animation', "
            "'walkthrough') when render_type is html."
        ),
    )
    visual_elements: list[str] = Field(
        default_factory=list,
        description="Key visual elements to include (shapes, labels, axes, colors, etc.).",
    )
    rationale: str = Field(
        default="",
        description="Why this render_type was chosen over the alternative.",
    )
    visual_genre: VisualGenre = Field(
        default="",
        description=(
            "Teaching-oriented sub-type that drives the code-generation style, "
            "routed on the user's intent (the verb), not the topic (the noun): "
            "'flowchart'/'structural' for reference maps, 'illustrative' for "
            "intuition/'how does X work' spatial metaphors, 'stepper' for "
            "cyclic or staged walkthroughs, 'chart' for quantitative data, "
            "'interactive'/'mockup'/'art' for the matching HTML/SVG experiences. "
            "Empty when no sub-type applies."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _drop_off_enum_values(cls, data: Any) -> Any:
        """Degrade an invented enum value instead of failing the whole render.

        Models regularly answer with a genre or render type that is not in the
        prompt's list ("simulation", "diagram"). Both fields are enums, so
        validation used to abort generation over a label that no downstream
        stage strictly needs — the genre only selects a code-generation style,
        and svg is the universal fallback render.
        """
        if not isinstance(data, dict):
            return data
        genre = str(data.get("visual_genre") or "").strip().lower()
        if genre not in get_args(VisualGenre):
            logger.warning("Discarding unknown visual_genre %r", genre)
            genre = ""
        render_type = _render_type(data.get("render_type"))
        if render_type is None:
            logger.warning(
                "Falling back to svg for unknown render_type %r", data.get("render_type")
            )
            render_type = "svg"
        # DeepSteam: the brief only guides the drawing. A field that is null, a
        # list or an object used to end the whole drawing with a type error.
        elements = data.get("visual_elements")
        if isinstance(elements, dict):
            elements = list(elements.values())
        elif not isinstance(elements, list):
            elements = passage(elements, 2000).splitlines()
        texts = {
            name: passage(data.get(name), 4000)
            for name in ("description", "caption", "data_description", "chart_type", "rationale")
        }
        return {
            **data,
            **texts,
            "render_type": render_type,
            "visual_genre": genre,
            "visual_elements": unique(words(item, 400) for item in elements),
        }


class ReviewResult(BaseModel):
    """Output of the review / optimization stage."""

    optimized_code: str = Field(
        description="The final (potentially optimized) visualization code.",
    )
    changed: bool = Field(
        default=False,
        description="Whether the reviewer made modifications.",
    )
    review_notes: str = Field(
        default="",
        description="Notes on what was checked or changed.",
    )
