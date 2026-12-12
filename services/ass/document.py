"""Parse ASS dialogue while preserving every non-text byte of the template."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from pathlib import Path

from services.srt import SrtBlock, parse_srt, serialize_srt
from services.srt.timecode import format_timecode


_EVENT_LINE_RE = re.compile(
    r"^(?P<leading>\s*)(?P<kind>Dialogue|Comment)(?P<colon>\s*:\s*)", re.I
)
_OVERRIDE_RE = re.compile(r"\{[^{}]*\}")
_DRAWING_MODE_RE = re.compile(r"\\p(\d+)", re.I)
_PROTECTED_TOKEN_RE = re.compile(r"⟪ASS_(\d+)⟫")
_RESERVED_TOKEN = re.compile(r"⟪ASS_\d+⟫")


class AssFormatError(ValueError):
    """Raised when an ASS file cannot be preserved safely."""


@dataclass(frozen=True)
class AssDialogue:
    line_index: int
    prefix: str
    suffix: str
    start_seconds: float
    end_seconds: float
    source_text: str
    protected_text: str
    protected_values: tuple[str, ...]
    translatable: bool


@dataclass(frozen=True)
class AssDocument:
    path: Path
    text: str
    encoding: str
    bom: bytes
    sha256: str
    lines: tuple[str, ...]
    dialogues: tuple[AssDialogue, ...]

    @classmethod
    def read(cls, path: str | Path) -> "AssDocument":
        source = Path(path).expanduser().resolve()
        raw = source.read_bytes()
        encoding, bom = _detect_encoding(raw)
        payload = raw[len(bom) :]
        try:
            text = payload.decode(encoding)
        except UnicodeDecodeError as error:
            raise AssFormatError(
                f"ASS subtitle must be UTF-8 or UTF-16: {source}"
            ) from error

        lines = tuple(text.splitlines(keepends=True))
        dialogues = tuple(_parse_dialogues(lines))
        if not any(item.translatable for item in dialogues):
            raise AssFormatError(
                f"ASS contains no translatable Dialogue events: {source}"
            )
        return cls(
            path=source,
            text=text,
            encoding=encoding,
            bom=bom,
            sha256=hashlib.sha256(raw).hexdigest(),
            lines=lines,
            dialogues=dialogues,
        )

    @property
    def translatable_dialogues(self) -> list[AssDialogue]:
        return [item for item in self.dialogues if item.translatable]

    def source_blocks(self) -> list[SrtBlock]:
        blocks: list[SrtBlock] = []
        used_timecodes: set[str] = set()
        for index, item in enumerate(self.translatable_dialogues, start=1):
            offset_ms = 0
            while True:
                start = item.start_seconds + offset_ms / 1000
                end = item.end_seconds + offset_ms / 1000
                timecode = f"{format_timecode(start)} --> {format_timecode(end)}"
                if timecode not in used_timecodes:
                    break
                offset_ms += 1
            used_timecodes.add(timecode)
            blocks.append(
                SrtBlock(
                    index=index,
                    timecode=timecode,
                    text=item.protected_text,
                )
            )
        return blocks

    def render(self, translated_blocks: list[SrtBlock]) -> bytes:
        items = self.translatable_dialogues
        source_blocks = self.source_blocks()
        if len(items) != len(translated_blocks):
            raise AssFormatError(
                "translated block count does not match ASS Dialogue count: "
                f"{len(translated_blocks)} != {len(items)}"
            )

        replacements: dict[int, str] = {}
        for expected_index, (item, block) in enumerate(
            zip(items, translated_blocks), start=1
        ):
            if block.index != expected_index:
                raise AssFormatError(
                    f"translated block index changed: {block.index} != {expected_index}"
                )
            expected_timecode = source_blocks[expected_index - 1].timecode
            if block.timecode != expected_timecode:
                raise AssFormatError(
                    f"translated block timecode changed in block {expected_index}"
                )
            restored = _restore_protected_text(
                block.text,
                item.protected_text,
                item.protected_values,
                expected_index,
            )
            replacements[item.line_index] = item.prefix + restored + item.suffix

        rendered = "".join(
            replacements.get(index, line) for index, line in enumerate(self.lines)
        )
        return self.bom + rendered.encode(self.encoding)


def extract_ass_to_srt(
    ass_path: str | Path,
    srt_path: str | Path,
) -> AssDocument:
    document = AssDocument.read(ass_path)
    output = Path(srt_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(serialize_srt(document.source_blocks()), encoding="utf-8")
    return document


def render_translated_ass(
    source_ass_path: str | Path,
    translated_srt_path: str | Path,
    output_ass_path: str | Path,
    expected_sha256: str | None = None,
) -> None:
    document = AssDocument.read(source_ass_path)
    if expected_sha256 is not None and document.sha256 != expected_sha256:
        raise AssFormatError(
            "source ASS changed after project creation; create a new local task "
            "or restore the original subtitle file"
        )
    blocks = parse_srt(Path(translated_srt_path).read_text(encoding="utf-8-sig"))
    output = Path(output_ass_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(document.render(blocks))


def render_visible_srt(
    source_ass_path: str | Path,
    translated_srt_path: str | Path,
    output_srt_path: str | Path,
    expected_sha256: str | None = None,
) -> None:
    document = AssDocument.read(source_ass_path)
    if expected_sha256 is not None and document.sha256 != expected_sha256:
        raise AssFormatError(
            "source ASS changed after project creation; create a new local task "
            "or restore the original subtitle file"
        )
    translated = parse_srt(
        Path(translated_srt_path).read_text(encoding="utf-8-sig")
    )
    items = document.translatable_dialogues
    source_blocks = document.source_blocks()
    if len(items) != len(translated):
        raise AssFormatError(
            "translated block count does not match ASS Dialogue count"
        )

    visible: list[SrtBlock] = []
    for expected_index, (item, source_block, block) in enumerate(
        zip(items, source_blocks, translated), start=1
    ):
        if block.index != expected_index or block.timecode != source_block.timecode:
            raise AssFormatError(
                f"translated block structure changed in block {expected_index}"
            )
        markers = _PROTECTED_TOKEN_RE.findall(block.text)
        if (
            markers != [f"{i:03d}" for i in range(len(item.protected_values))]
            or protected_token_layout(block.text)
            != protected_token_layout(item.protected_text)
        ):
            raise AssFormatError(
                f"protected ASS markers changed in block {block.index}"
            )
        text = block.text
        for index, value in enumerate(item.protected_values):
            marker = f"⟪ASS_{index:03d}⟫"
            if value.casefold() == r"\n":
                visible_value = "\n"
            elif value.casefold() == r"\h":
                visible_value = " "
            else:
                visible_value = ""
            text = text.replace(marker, visible_value, 1)
        text = "\n".join(part.strip() for part in text.splitlines()).strip()
        visible.append(
            SrtBlock(
                index=block.index,
                timecode=(
                    f"{format_timecode(item.start_seconds)} --> "
                    f"{format_timecode(item.end_seconds)}"
                ),
                text=text,
            )
        )

    output = Path(output_srt_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(serialize_srt(visible), encoding="utf-8")


def protected_tokens(text: str) -> tuple[str, ...]:
    """Return protected marker strings in their current order."""
    return tuple(match.group(0) for match in _PROTECTED_TOKEN_RE.finditer(text))


def protected_token_layout(text: str) -> tuple[bool, ...]:
    """Record which visible spans around protected markers contain content."""
    parts: list[bool] = []
    position = 0
    for match in _PROTECTED_TOKEN_RE.finditer(text):
        parts.append(bool(text[position : match.start()].strip()))
        position = match.end()
    parts.append(bool(text[position:].strip()))
    return tuple(parts)


def _detect_encoding(raw: bytes) -> tuple[str, bytes]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8", b"\xef\xbb\xbf"
    if raw.startswith(b"\xff\xfe"):
        return "utf-16-le", b"\xff\xfe"
    if raw.startswith(b"\xfe\xff"):
        return "utf-16-be", b"\xfe\xff"
    return "utf-8", b""


def _parse_dialogues(lines: tuple[str, ...]) -> list[AssDialogue]:
    in_events = False
    format_fields: list[str] | None = None
    result: list[AssDialogue] = []

    for line_index, line in enumerate(lines):
        content, suffix = _split_line_ending(line)
        stripped = content.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_events = stripped.casefold() == "[events]"
            format_fields = None
            continue
        if not in_events:
            continue
        if stripped.casefold().startswith("format:"):
            format_fields = [
                part.strip().casefold()
                for part in stripped.split(":", 1)[1].split(",")
            ]
            if not format_fields or format_fields[-1] != "text":
                raise AssFormatError(
                    "ASS [Events] Format must place Text as the final field"
                )
            continue

        match = _EVENT_LINE_RE.match(content)
        if match is None or match.group("kind").casefold() != "dialogue":
            continue
        if format_fields is None:
            raise AssFormatError("ASS Dialogue appeared before an Events Format line")

        payload_start = match.end()
        payload = content[payload_start:]
        text_start = _text_field_offset(payload, len(format_fields))
        fields = payload[:text_start].split(",")
        field_index = {name: index for index, name in enumerate(format_fields[:-1])}
        try:
            start = _parse_ass_time(fields[field_index["start"]])
            end = _parse_ass_time(fields[field_index["end"]])
        except (KeyError, IndexError) as error:
            raise AssFormatError(
                "ASS Events Format must contain Start and End fields"
            ) from error

        source_text = payload[text_start:]
        protected_text, protected_values = _protect_ass_text(source_text)
        visible = _PROTECTED_TOKEN_RE.sub("", protected_text)
        result.append(
            AssDialogue(
                line_index=line_index,
                prefix=content[:payload_start] + payload[:text_start],
                suffix=suffix,
                start_seconds=start,
                end_seconds=end,
                source_text=source_text,
                protected_text=protected_text,
                protected_values=protected_values,
                translatable=any(character.isalnum() for character in visible),
            )
        )
    return result


def _text_field_offset(payload: str, field_count: int) -> int:
    offset = 0
    for _ in range(field_count - 1):
        comma = payload.find(",", offset)
        if comma < 0:
            raise AssFormatError("ASS Dialogue has fewer fields than Events Format")
        offset = comma + 1
    return offset


def _split_line_ending(line: str) -> tuple[str, str]:
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith(("\n", "\r")):
        return line[:-1], line[-1]
    return line, ""


def _parse_ass_time(value: str) -> float:
    match = re.fullmatch(r"\s*(\d+):(\d{2}):(\d{2})[.](\d{2})\s*", value)
    if match is None:
        raise AssFormatError(f"invalid ASS timecode: {value!r}")
    hours, minutes, seconds, centiseconds = map(int, match.groups())
    return hours * 3600 + minutes * 60 + seconds + centiseconds / 100


def _protect_ass_text(text: str) -> tuple[str, tuple[str, ...]]:
    if _RESERVED_TOKEN.search(text):
        raise AssFormatError("ASS text contains reserved protection markers")
    if any(character in _OVERRIDE_RE.sub("", text) for character in "{}"):
        raise AssFormatError("ASS text contains an unbalanced override tag")

    values: list[str] = []
    parts: list[str] = []
    position = 0
    drawing_mode = 0

    def protect(value: str) -> str:
        marker = f"⟪ASS_{len(values):03d}⟫"
        values.append(value)
        return marker

    for match in _OVERRIDE_RE.finditer(text):
        segment = text[position : match.start()]
        parts.append(
            protect(segment)
            if drawing_mode and segment
            else _protect_escapes(segment, protect)
        )
        override = match.group(0)
        parts.append(protect(override))
        for mode in _DRAWING_MODE_RE.findall(override):
            drawing_mode = int(mode)
        position = match.end()

    tail = text[position:]
    parts.append(
        protect(tail)
        if drawing_mode and tail
        else _protect_escapes(tail, protect)
    )
    return "".join(parts), tuple(values)


def _protect_escapes(text: str, protect) -> str:
    output: list[str] = []
    position = 0
    for match in re.finditer(r"\\[Nnh]", text):
        output.append(text[position : match.start()])
        output.append(protect(match.group(0)))
        position = match.end()
    output.append(text[position:])
    return "".join(output)


def _restore_protected_text(
    translated: str,
    source_protected_text: str,
    protected_values: tuple[str, ...],
    block_index: int,
) -> str:
    expected = [f"{index:03d}" for index in range(len(protected_values))]
    actual = _PROTECTED_TOKEN_RE.findall(translated)
    if actual != expected:
        raise AssFormatError(
            f"protected ASS markers changed in block {block_index}: "
            f"expected {expected}, got {actual}"
        )
    if protected_token_layout(translated) != protected_token_layout(
        source_protected_text
    ):
        raise AssFormatError(
            f"protected ASS marker layout changed in block {block_index}"
        )
    one_line = "".join(translated.splitlines())
    for index, value in enumerate(protected_values):
        one_line = one_line.replace(f"⟪ASS_{index:03d}⟫", value, 1)
    if _PROTECTED_TOKEN_RE.search(one_line):
        raise AssFormatError(f"unexpected ASS marker remains in block {block_index}")
    return one_line
