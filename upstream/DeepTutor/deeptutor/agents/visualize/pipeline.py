"""Orchestrates the three-stage visualization generation flow."""

from __future__ import annotations

from typing import Any, Callable

from deeptutor.core.context import Attachment

from .agents import AnalysisAgent, CodeGeneratorAgent, ReviewAgent
from .models import ReviewResult, VisualizationAnalysis
from .utils import validate_visualization


class VisualizePipeline:
    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str | None,
        api_version: str | None,
        language: str = "en",
        trace_callback: Callable[[dict[str, Any]], Any] | None = None,
    ) -> None:
        self.analysis_agent = AnalysisAgent(
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            language=language,
        )
        self.code_agent = CodeGeneratorAgent(
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            language=language,
        )
        self.review_agent = ReviewAgent(
            api_key=api_key,
            base_url=base_url,
            api_version=api_version,
            language=language,
        )
        self.set_trace_callback(trace_callback)

    def set_trace_callback(self, callback: Callable[[dict[str, Any]], Any] | None) -> None:
        for agent in (self.analysis_agent, self.code_agent, self.review_agent):
            agent.set_trace_callback(callback)

    async def run_analysis(
        self,
        *,
        user_input: str,
        history_context: str,
        render_mode: str = "auto",
        attachments: list[Attachment] | None = None,
    ) -> VisualizationAnalysis:
        return await self.analysis_agent.process(
            user_input=user_input,
            history_context=history_context,
            render_mode=render_mode,
            attachments=attachments,
        )

    async def run_code_generation(
        self,
        *,
        user_input: str,
        history_context: str,
        analysis: VisualizationAnalysis,
    ) -> str:
        return await self.code_agent.process(
            user_input=user_input,
            history_context=history_context,
            analysis=analysis,
        )

    async def draw(
        self, *, user_input: str, history_context: str, render_mode: str
    ) -> tuple[VisualizationAnalysis, ReviewResult]:
        """DeepSteam: a drawing that passes the local check, or ``ValueError``.

        One repair call is spent on what cannot be put right without the model.
        """
        analysis = await self.run_analysis(
            user_input=user_input, history_context=history_context, render_mode=render_mode
        )
        code = await self.run_code_generation(
            user_input=user_input, history_context=history_context, analysis=analysis
        )
        ok, error = validate_visualization(code, analysis.render_type)
        if ok:
            return analysis, ReviewResult(
                optimized_code=code, changed=False, review_notes="Passed local validation."
            )
        if analysis.render_type == "html":
            # A whole page neither fits into a JSON field nor into a targeted
            # fix: it mostly failed because it was too long. Write a new one.
            again = await self.run_code_generation(
                user_input=user_input,
                history_context=f"{history_context}\n\nThe previous page was rejected: {error}",
                analysis=analysis,
            )
            review = ReviewResult(optimized_code=again, changed=True, review_notes=error)
        else:
            review = await self.run_repair(
                user_input=user_input, analysis=analysis, code=code, error=error
            )
        ok, error = validate_visualization(review.optimized_code, analysis.render_type)
        if not ok:
            raise ValueError(f"the drawing cannot be shown after one repair: {error}")
        return analysis, review

    async def run_repair(
        self,
        *,
        user_input: str,
        analysis: VisualizationAnalysis,
        code: str,
        error: str,
    ) -> ReviewResult:
        return await self.review_agent.process(
            user_input=user_input,
            analysis=analysis,
            code=code,
            error=error,
        )


__all__ = ["VisualizePipeline"]
