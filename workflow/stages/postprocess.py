"""Post-translation workflow stages."""

from project import InputType, Project
from services.ass import render_translated_ass, render_visible_srt
from services.finalize import finalize_and_export
from services.postprocess import (
    glossary_check_subtitles,
    refine_subtitles,
)


def refine_project_subtitles(project: Project) -> None:
    refine_subtitles(project)


def glossary_check_project_subtitles(project: Project) -> None:
    glossary_check_subtitles(project)


def finalize_project_subtitles(project: Project) -> None:
    if project.glossary_checked_srt_path.exists():
        srt_source = project.glossary_checked_srt_path
    elif project.refined_srt_path.exists():
        srt_source = project.refined_srt_path
    else:
        srt_source = project.translated_path
    input_type = getattr(project, "input_type", InputType.ONLINE)
    if input_type == InputType.LOCAL_ASS:
        if project.local_subtitle_path is None:
            raise ValueError("Local ASS source path is missing")
        render_translated_ass(
            project.local_subtitle_path,
            srt_source,
            project.ass_path,
            expected_sha256=project.local_subtitle_sha256,
        )
        render_visible_srt(
            project.local_subtitle_path,
            srt_source,
            project.finalized_srt_path,
            expected_sha256=project.local_subtitle_sha256,
        )
        return
    finalize_and_export(
        srt_source,
        project.ass_path,
        finalized_srt_path=project.finalized_srt_path,
        pre_pass_path=project.pre_pass_path,
    )
