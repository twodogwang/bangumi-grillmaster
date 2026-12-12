"""Pre-pass system-instruction assembly from prompt `.md` files.

The base instruction and conditional blocks live as `.md` under `prompts/`. The
audio-bearing phrasing in the base instruction is swapped out when the selected
backend cannot ingest audio (the agent backends), so the model is never told it
has an audio track it did not receive.
"""

from __future__ import annotations

from pathlib import Path

_DIR = Path(__file__).parent / "prompts"


def _load(name: str) -> str:
    return (_DIR / name).read_text(encoding="utf-8")


pre_pass_instruction = _load("pre_pass.md")
OFFICIAL_SOURCE_METADATA_INSTRUCTION = _load("official_source_metadata.md")
OFFICIAL_SUBTITLE_INSTRUCTION = _load("official_subtitle.md")
FIXED_GLOSSARY_INSTRUCTION = _load("fixed_glossary.md")
FIXED_GLOSSARY_FULL_INSTRUCTION = _load("fixed_glossary_full.md")
PARENT_PRE_PASS_INSTRUCTION = _load("parent_pre_pass.md")


# (find, replace) pairs applied to the base instruction when no audio is
# available. Each `find` MUST occur verbatim in pre_pass.md — a unit test
# asserts this so silent drift is caught. Only the base instruction is
# conditioned; the conditional blocks mention audio only as one option among
# image/SRT/ASR evidence, which is harmless when audio is simply absent.
_NO_AUDIO_SUBS: list[tuple[str, str]] = [
    (
        "along with the **Full Source Audio**, the supplied **Reference "
        "Images**, and program title/description. Treat the images as the "
        "truth source for visible facts, the audio as the truth source for "
        "spoken content and tone, and the ASR SRT as the timing/text scaffold "
        "to audit.",
        "along with the supplied **Reference Images** and program "
        "title/description. Treat the images as the truth source for visible "
        "facts and the ASR SRT as the (fallible) transcript and timing/text "
        "scaffold to audit. No audio track is available for this run.",
    ),
    (
        "3. **Full Source Audio** — The original audio track. Crucial for "
        "understanding the true context, tone, and identifying ASR errors.\n",
        "3. **Source Audio** — NOT available for this run; rely on the SRT "
        "text, reference images, and program description instead.\n",
    ),
    (
        "comedic style based on the audio vibe.",
        "comedic style based on the SRT dialogue and reference images.",
    ),
    (
        "ASR corrections (CRITICAL: Verify via Audio. If the source text has "
        "misrecognized text but you hear the correct term in the audio, map "
        "the incorrect text to the correct translation.",
        "ASR corrections (CRITICAL: cross-check against the reference images, "
        "program description, and surrounding context. If the source text is "
        "misrecognized but the correct term is recoverable from that evidence, "
        "map the incorrect text to the correct translation.",
    ),
    (
        "Scan the full SRT, listen to the audio, inspect the images, and "
        "check the program description thoroughly",
        "Scan the full SRT, inspect the images, and check the program "
        "description thoroughly",
    ),
    (
        "**tone_notes**: ~100 chars on register/energy derived directly from "
        "listening to the audio.",
        "**tone_notes**: ~100 chars on register/energy inferred from the SRT "
        "dialogue, reference images, and program description.",
    ),
    (
        "inserted captions, and scene/location changes when they conflict "
        "with audio impressions or ASR text.",
        "inserted captions, and scene/location changes when they conflict "
        "with the ASR text.",
    ),
]


def build_pre_pass_instruction(*, has_audio: bool) -> str:
    """Return the base pre-pass instruction, audio-conditioned.

    ``has_audio=True`` returns the base instruction unchanged.
    ``has_audio=False`` swaps audio-bearing phrasing for image/SRT-only
    phrasing.
    """
    text = pre_pass_instruction
    if not has_audio:
        for find, repl in _NO_AUDIO_SUBS:
            text = text.replace(find, repl)
    return text


def localize_pre_pass_instruction(
    text: str,
    *,
    source_language: str,
    target_language: str,
    source_kind: str,
) -> str:
    if target_language == "zh-CN":
        replacements = (
            ("Traditional Chinese (Taiwan)", "Simplified Chinese (Mainland China)"),
            ("Traditional Chinese", "Simplified Chinese"),
            ("Taiwan Mandarin", "Mainland Mandarin"),
            ("Taiwanese/common Chinese", "established/common Chinese"),
            ("Taiwanese conventions", "Simplified Chinese conventions"),
            ("Taiwan distribution titles", "Chinese distribution titles"),
            ("Taiwan kanji forms", "Simplified Chinese character forms"),
            ("Taiwanese", "Chinese"),
            ("Taiwan", "Mainland China"),
            ("台灣繁體中文", "中国大陆简体中文"),
        )
        for find, replacement in replacements:
            text = text.replace(find, replacement)
    return (
        text
        + "\n\n## Run-specific language contract\n"
        + f"- Source subtitle language: {source_language}.\n"
        + f"- Source subtitle kind: {source_kind}.\n"
        + f"- Required target locale: {target_language}.\n"
        + "- Every Chinese field in the JSON briefing must use the required "
        "target locale directly; do not generate another Chinese variant and "
        "convert it afterward.\n"
        + (
            "- Ignore base-prompt examples that convert Japanese shinjitai "
            "into non-simplified forms such as 猪→豬 or 弥→彌. Keep or "
            "convert names and terms directly into Mainland simplified "
            "characters, including all examples and JSON values.\n"
            if target_language == "zh-CN"
            else ""
        )
        + (
            "- The imported subtitle language is not Japanese. Analyze and "
            "translate its actual language directly; do not rewrite it as a "
            "Japanese transcript first.\n"
            if source_language.casefold() != "ja"
            else ""
        )
        + (
            "- This source was imported from an external ASS file. Treat its "
            "dialogue as the primary transcript rather than assuming it was "
            "generated by ASR; audio and images may still resolve subtitle "
            "mistakes or ambiguity.\n"
            if source_kind == "imported-ass"
            else ""
        )
    )
