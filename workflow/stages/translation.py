"""Pre-pass and chunk translation workflow stages."""

from loguru import logger

from project import InputType, Project
from services.progress import NoopProgressReporter
from services.translate import Translate, TranslationError, TranslationRequest


def make_translation_request(project: Project) -> TranslationRequest:
    """Build the request shared by the pre-pass and chunk stages."""
    source_language = getattr(project, "source_language", "ja")
    target_language = getattr(project, "target_language", "zh-TW")
    if not isinstance(source_language, str):
        source_language = "ja"
    if not isinstance(target_language, str):
        target_language = "zh-TW"
    input_type = getattr(project, "input_type", InputType.ONLINE)
    is_local_ass = (
        isinstance(input_type, (InputType, str))
        and input_type == InputType.LOCAL_ASS
    )
    return TranslationRequest(
        video_description=project.translation_hint,
        srt_path=project.srt_path,
        video_path=project.video_path,
        audio_path=project.audio_path,
        output_path=project.translated_path,
        pre_pass_path=project.pre_pass_path,
        pre_pass_cache_dir=project.pre_pass_cache_dir,
        chunks_cache_dir=project.chunks_cache_dir,
        source_language=source_language,
        target_language=target_language,
        source_kind="imported-ass" if is_local_ass else "asr-srt",
        source_metadata_context=project.source_metadata_context(),
        parent_pre_pass_context=project.parent_pre_pass_context(),
        official_subtitle_path=(
            project.official_subtitle_path
            if project.official_subtitle_path.exists()
            else None
        ),
    )


def run_pre_pass(project: Project) -> None:
    translator = Translate()
    try:
        prepass_result = translator.run_pre_pass(
            make_translation_request(project)
        )
    except TranslationError as e:
        if e.summary.total_cost > 0:
            project.add_cost("gemini", e.summary.total_cost)
        logger.error(
            f"Stage failed: Pre-pass partial cost "
            f"${e.summary.total_cost:.4f}"
        )
        raise

    if prepass_result.total_cost > 0:
        project.add_cost("gemini", prepass_result.total_cost)


def translate_chunks(
    project: Project, progress: NoopProgressReporter
) -> None:
    translator = Translate()
    try:
        translation_result = translator.translate_chunks(
            make_translation_request(project),
            progress=progress,
        )
    except TranslationError as e:
        if e.summary.total_cost > 0:
            project.add_cost("gemini", e.summary.total_cost)
        logger.error(
            f"Stage failed: Translation partial cost "
            f"${e.summary.total_cost:.4f} "
            f"(completed {e.summary.completed_chunks}/{e.summary.num_chunks}, "
            f"retries={e.summary.retries})"
        )
        raise

    if translation_result.total_cost > 0:
        project.add_cost("gemini", translation_result.total_cost)
