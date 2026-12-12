"""Agent-driven Traditional Chinese subtitle refinement."""

from __future__ import annotations

from pathlib import Path

from loguru import logger

from project import Project
from settings import settings
from services.media import MediaProcessor
from services.inference import Backend, is_agent_backend, run_inference
from services.inference.tools import build_refine_frame_tool_instruction
from ._srt_guard import (
    parse_srt_file as _parse_srt,
    validate_srt_against_source as _validate_refined_srt,
)


_PROMPT = (Path(__file__).parent / "prompts" / "refine.md").read_text(
    encoding="utf-8"
)


class RefinementValidationError(RuntimeError):
    """Raised when the refined SRT structurally diverges from the source."""


def refine_subtitles(project: Project) -> None:
    """Run agent refinement and structurally validate the output."""
    if project.refined_srt_path.exists():
        logger.info(
            f"Refined SRT already exists, skipping agent invocation: "
            f"{project.refined_srt_path}"
        )
        return

    if not project.translated_path.exists():
        raise RefinementValidationError(
            f"translated SRT missing before refinement: {project.translated_path}"
        )

    project.refine_cache_dir.mkdir(parents=True, exist_ok=True)

    spec = settings.agent_postprocess_model
    backend = Backend(spec.backend)
    logger.info(
        f"Invoking {backend.value} for subtitle refinement: {project.id}"
    )
    # Offer the on-demand frame tool only to a backend that can run it. The
    # stage-specific wrapper writes into `.refine/extra_frames`; window = the
    # whole video.
    prompt = _localized_prompt(project)
    if is_agent_backend(backend):
        try:
            video_end = MediaProcessor.get_media_duration(project.video_path)
        except Exception:
            video_end = 0.0
        prompt += "\n\n" + build_refine_frame_tool_instruction(
            project.project_path,
            0.0,
            video_end,
        )
    run_inference(
        backend=backend,
        prompt=prompt,
        cwd=project.project_path,
        model=spec.model,
        reasoning_effort=spec.reasoning_effort,
        web_search=is_agent_backend(backend),
    )

    if not project.refined_srt_path.exists():
        raise RefinementValidationError(
            f"agent did not produce refined SRT: {project.refined_srt_path}"
        )

    errors = _validate_refined_srt(
        project.translated_path, project.refined_srt_path
    )
    if errors:
        raise RefinementValidationError(
            "refined SRT failed structural validation:\n" + "\n".join(errors)
        )

    logger.info(
        f"Refined SRT validated: "
        f"{len(_parse_srt(project.refined_srt_path))} blocks"
    )

    if not project.refine_report_path.exists():
        logger.warning(
            f"Refinement report missing (expected at "
            f"{project.refine_report_path})"
        )


def _localized_prompt(project: Project) -> str:
    prompt = _PROMPT
    if project.target_language == "zh-CN":
        prompt = prompt.replace(
            "Traditional Chinese (Taiwan)",
            "Simplified Chinese (Mainland China)",
        )
        prompt = prompt.replace(
            "Taiwanese Traditional Chinese", "Mainland Simplified Chinese"
        )
        prompt = prompt.replace("Taiwanese Mandarin", "Mainland Mandarin")
        prompt = prompt.replace(
            "Taiwan Traditional Chinese", "Mainland Simplified Chinese"
        )
        prompt = prompt.replace("Taiwanese", "Mainland Chinese")
        prompt = prompt.replace("Taiwan", "Mainland China")
        prompt = prompt.replace("Traditional Chinese", "Simplified Chinese")
        prompt = prompt.replace("繁體中文", "简体中文")
        prompt = prompt.replace("台灣", "中国大陆")
    if project.target_suffix != "cht":
        prompt = prompt.replace("video.cht", f"video.{project.target_suffix}")
    if project.is_local_ass:
        prompt = prompt.replace("video.ja", project.srt_path.stem)
        prompt += (
            "\n\nThis project uses an imported external ASS subtitle as the "
            "source transcript. Tokens shaped like `⟪ASS_000⟫` are immutable "
            "style markers: preserve every token exactly once and in order. "
            f"The required target locale is {project.target_language}.\n"
            "Ignore any earlier target-locale wording or non-simplified "
            "examples that conflict with this contract.\n"
        )
    return prompt
