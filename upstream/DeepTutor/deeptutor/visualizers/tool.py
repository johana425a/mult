"""Agent-loop submission tool for validated visualization envelopes."""

from __future__ import annotations

from html import escape
import json
import re
from typing import Any

from deeptutor.agents.visualize.settling import code_of, fenced_blocks
from deeptutor.agents.visualize.utils import MERMAID_KEYWORDS
from deeptutor.core.context import UnifiedContext
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolParameter, ToolResult
from deeptutor.product_brand import PRODUCT_NAME

from .protocol import (
    REQUESTED_VISUALIZER_KEY,
    VISUALIZATION_DRAFT_KEY,
    VISUALIZATION_RESULT_KEY,
    RendererRef,
    VisualizationEnvelope,
    VisualizationInteraction,
    VisualizationPayload,
    VisualizationPresentation,
    VisualizerPlugin,
)
from .registry import VisualizerRegistry, get_visualizer_registry


class SubmitVisualizationTool(BaseTool):
    """The only commit point from the chat loop into the canvas protocol."""

    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="submit_visualization",
            description=(
                f"Validate and submit one complete visualization to {PRODUCT_NAME}'s canvas. "
                "Call this after choosing an installed visualizer and generating its exact "
                "payload. If validation fails, repair the payload and call again."
            ),
            parameters=[
                ToolParameter(
                    name="visualizer",
                    type="string",
                    description=(
                        "Installed visualization type to render. Use one exact id "
                        "from the visualization protocol in the system prompt."
                    ),
                ),
                ToolParameter(
                    name="payload",
                    type="string",
                    description=(
                        "Complete raw payload in the selected type's declared format. "
                        "Do not wrap it in Markdown fences."
                    ),
                ),
                ToolParameter(
                    name="title", type="string", description="Short title.", required=False
                ),
                ToolParameter(
                    name="description",
                    type="string",
                    required=False,
                    description="One sentence explaining what to explore or notice.",
                ),
                ToolParameter(
                    name="alt_text",
                    type="string",
                    required=False,
                    description="Accessible description of the important visual content.",
                ),
            ],
        )

    async def execute(self, **kwargs: Any) -> ToolResult:
        context = kwargs.get("_visualize_context")
        if not isinstance(context, UnifiedContext):
            return ToolResult(content="Visualization context is unavailable.", success=False)
        registry = kwargs.get("_visualizer_registry")
        if not isinstance(registry, VisualizerRegistry):
            registry = get_visualizer_registry()
        requested = kwargs.get("_requested_visualizer") or context.metadata.get(
            REQUESTED_VISUALIZER_KEY
        )
        return submit(
            context,
            registry,
            requested=str(requested or "auto").strip().lower(),
            visualizer=str(kwargs.get("visualizer") or ""),
            payload=kwargs.get("payload"),
            title=str(kwargs.get("title") or "").strip(),
            description=str(kwargs.get("description") or "").strip(),
            alt_text=str(kwargs.get("alt_text") or "").strip(),
        )


def submit(
    context: UnifiedContext,
    registry: VisualizerRegistry,
    *,
    requested: str,
    visualizer: str,
    payload: Any,
    title: str = "",
    description: str = "",
    alt_text: str = "",
) -> ToolResult:
    """Commit one payload, or say what has to change.

    DeepSteam (ADR 0045): a payload that can be shown but misses a quality rule
    is sent back once and kept meanwhile. The next one that can be shown is
    accepted, and a turn that ends without one shows the kept payload. A canvas
    used to stay empty because a chart had no label or a button no "reset".
    """
    # A JSON payload sometimes arrives as an object instead of as text.
    raw = json.dumps(payload, ensure_ascii=False) if isinstance(payload, dict | list) else str(payload or "")
    visualizer_id = _visualizer_id(visualizer, registry, raw, requested)
    if requested != "auto" and visualizer_id != requested:
        return ToolResult(
            content=(
                f"The user fixed the visualization type to '{requested}', but the "
                f"submission used '{visualizer_id}'. Regenerate it as '{requested}'."
            ),
            success=False,
        )
    plugin = registry.get(visualizer_id)
    if plugin is None or not plugin.manifest.agentic:
        available = ", ".join(item.manifest.id for item in registry.agentic())
        return ToolResult(
            content=f"Visualizer '{visualizer_id}' is unavailable. Available: {available}",
            success=False,
        )

    if visualizer_id == "svg":
        raw = _with_accessible_text(code_of(raw, "svg"), title, description or alt_text)
    ok, data, error = plugin.validate_payload(raw)
    advised = VISUALIZATION_DRAFT_KEY in context.metadata
    if not ok:
        shown, data, _ = plugin.drawable_payload(raw)
        if shown:
            context.metadata[VISUALIZATION_DRAFT_KEY] = _envelope(
                plugin, data, title, description, alt_text
            )
        if not (shown and advised):
            return ToolResult(
                content=(
                    f"{plugin.manifest.display_name} payload validation failed: {error}. "
                    "Repair the concrete issue and submit the complete payload again."
                ),
                success=False,
                metadata={"visualizer": visualizer_id, "validation_error": error},
            )

    context.metadata[VISUALIZATION_RESULT_KEY] = envelope = _envelope(
        plugin, data, title, description, alt_text
    )
    return ToolResult(
        content=(
            f"Visualization accepted as {visualizer_id}. The canvas payload is committed. "
            "Finish without repeating the payload."
        ),
        metadata={
            "visualizer": visualizer_id,
            "schema_version": envelope["schema_version"],
            "visualization_submitted": True,
        },
    )


def submit_from_text(context: UnifiedContext, registry: VisualizerRegistry, text: str) -> bool:
    """Commit the drawing a model wrote into its answer instead of submitting it.

    Models without tool calling have no other way, and others forget the call.
    The longest block of a known kind counts; an answer without one changes nothing.
    """
    requested = str(context.metadata.get(REQUESTED_VISUALIZER_KEY) or "auto").strip().lower()
    blocks = sorted(fenced_blocks(text), key=lambda block: -len(block[1])) or [("", text or "")]
    for tag, body in blocks:
        kind = guessed_type(body)
        if requested != "auto" and kind != requested and tag != requested:
            continue
        name = requested if requested != "auto" else kind or tag
        if registry.get(name) is None:
            continue
        submit(context, registry, requested=requested, visualizer=name, payload=body)
        if use_draft(context):
            return True
    return False


def use_draft(context: UnifiedContext) -> bool:
    """Whether the turn has something to show, a kept payload included."""
    if not context.metadata.get(VISUALIZATION_RESULT_KEY):
        if draft := context.metadata.get(VISUALIZATION_DRAFT_KEY):
            context.metadata[VISUALIZATION_RESULT_KEY] = draft
    return bool(context.metadata.get(VISUALIZATION_RESULT_KEY))


def guessed_type(payload: str) -> str:
    """The visualizer a payload is written for, or nothing."""
    text = payload.strip()
    lower = text[:4000].lower()
    if "<!doctype html" in lower or "<html" in lower:
        return "html"
    if "<svg" in lower:
        return "svg"
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    if first == "mindmap":
        return "mindmap"
    if first.startswith(MERMAID_KEYWORDS):
        return "mermaid"
    if text.startswith("{") and "datasets" in text:
        return "chartjs"
    if text.startswith("{") and '"commands"' in text:
        return "geogebra"
    return ""


def _visualizer_id(name: str, registry: VisualizerRegistry, payload: str, requested: str) -> str:
    """The installed type a model means by *name*: "Chart.js" is "chartjs"."""
    given = name.strip().lower()
    if registry.get(given) is not None:
        return given
    plain = re.sub(r"[^a-z0-9]", "", given)
    for item in registry.agentic():
        names = (item.manifest.id, item.manifest.display_name)
        if plain and plain in {re.sub(r"[^a-z0-9]", "", known.lower()) for known in names}:
            return item.manifest.id
    if given:
        return given
    return requested if requested != "auto" else guessed_type(payload)


def _with_accessible_text(svg: str, title: str, description: str) -> str:
    """The title and description of the call, where the drawing has none itself."""
    head = re.search(r"<svg\b[^>]*>", svg, re.I)
    if head is None:
        return svg
    lower = svg.lower()
    added = "".join(
        f"<{tag}>{escape(text)}</{tag}>"
        for tag, text in (("title", title or description), ("desc", description or title))
        if text and f"<{tag}" not in lower
    )
    return svg[: head.end()] + added + svg[head.end() :]


def _envelope(
    plugin: VisualizerPlugin, data: Any, title: str, description: str, alt_text: str
) -> dict[str, Any]:
    manifest = plugin.manifest
    iframe = manifest.render_target == "iframe"
    return VisualizationEnvelope(
        render_type=manifest.id,
        renderer=RendererRef(
            id=manifest.id,
            version=manifest.version,
            target=manifest.render_target,
            native_renderer=manifest.native_renderer,
            entry_url=f"/api/visualizers/{manifest.id}/assets/{manifest.renderer_entry}" if iframe else "",
        ),
        payload=VisualizationPayload(format=manifest.payload_format, data=data),
        presentation=VisualizationPresentation(
            title=title[:160], description=description[:1000], alt_text=alt_text[:2000]
        ),
        interaction=VisualizationInteraction(events=["prompt", "resize"] if iframe else []),
        fallback={"renderer": "svg"} if manifest.id != "svg" else {},
    ).model_dump(mode="json")


VISUALIZER_TOOL_TYPES: tuple[type[BaseTool], ...] = (SubmitVisualizationTool,)

__all__ = [
    "SubmitVisualizationTool",
    "VISUALIZER_TOOL_TYPES",
    "guessed_type",
    "submit",
    "submit_from_text",
    "use_draft",
]
