"""Splitting a transcript into overlapping chunks that each fit into one model call."""

from collections.abc import Sequence
from typing import NamedTuple

from app.schemas import Segment


def estimate_tokens(text: str) -> int:
    """Estimate the token count as one token per three UTF-8 bytes, rounded up.

    Measured with Gemini's own counter, this is within 2% for transcripts, whose names and times
    need more tokens than plain prose, and about a third too high for prose, which is the safe side.
    Every provider has its own tokenizer, so an estimate keeps chunking offline and repeatable.
    """
    return (len(text.encode()) + 2) // 3


class Turn(NamedTuple):
    """What one chunk shows of a segment: normally all of it, or a part of a very long one."""

    segment: Segment
    text: str

    def render(self) -> str:
        return (
            f"{self.segment.ordinal} | {self.segment.timestamp} | {self.segment.speaker} | "
            f"{self.text}"
        )


class Chunk(NamedTuple):
    turns: list[Turn]

    @property
    def first(self) -> int:
        return self.turns[0].segment.ordinal

    @property
    def last(self) -> int:
        return self.turns[-1].segment.ordinal

    def render(self) -> str:
        return "\n".join(turn.render() for turn in self.turns)


def split_into_chunks(
    segments: Sequence[Segment], target_tokens: int, overlap_percent: int
) -> list[Chunk]:
    """Split segments, given in order, into chunks of at most ``target_tokens``.

    A chunk contains whole turns, and the next one repeats the last turns of the previous one, up to
    ``overlap_percent`` of the target. A commitment that spans a boundary is therefore complete in
    at least one chunk. A turn longer than the overlap is first cut at spaces into parts, so that
    it cannot push a chunk over the limit or prevent an overlap. Its parts keep the ID, time and
    speaker of the segment, and quotes are still checked against the whole segment.

    Every part is added once and stepped back over at most once per boundary, so this takes O(n)
    time and memory for n characters of text.
    """
    overlap_tokens = target_tokens * overlap_percent // 100
    parts = [
        turn for segment in segments for turn in _split_long_turn(segment, max(overlap_tokens, 50))
    ]
    sizes = [estimate_tokens(part.render()) + 1 for part in parts]  # 1 for the line break

    chunks = []
    start = 0
    while start < len(parts):
        end, total = start, 0
        while end < len(parts) and (end == start or total + sizes[end] <= target_tokens):
            total += sizes[end]
            end += 1
        chunks.append(Chunk(_join_parts(parts[start:end])))
        if end == len(parts):
            break
        # Step back for the overlap, but never to the same start: each chunk must make progress.
        next_start, repeated = end, 0
        while next_start - 1 > start and repeated + sizes[next_start - 1] <= overlap_tokens:
            next_start -= 1
            repeated += sizes[next_start]
        start = next_start
    return chunks


def _split_long_turn(segment: Segment, max_tokens: int) -> list[Turn]:
    """Cut a turn at spaces so that each rendered part has at most ``max_tokens``, losing no text.

    A single word longer than that is cut anywhere.
    """
    if estimate_tokens(Turn(segment, segment.text).render()) <= max_tokens:
        return [Turn(segment, segment.text)]
    prefix_tokens = estimate_tokens(Turn(segment, "").render())
    # A character has at most four bytes, so this many characters always fit.
    width = max((max_tokens - prefix_tokens) * 3 // 4, 20)
    parts = []
    start = 0
    while start < len(segment.text):
        end = start + width
        if end < len(segment.text):
            space = segment.text.rfind(" ", start, end)
            end = space + 1 if space > start else end
        parts.append(Turn(segment, segment.text[start:end]))
        start = end
    return parts


def _join_parts(parts: Sequence[Turn]) -> list[Turn]:
    """Merge neighbouring parts of the same segment, so that the model sees one continuous turn."""
    turns: list[Turn] = []
    for part in parts:
        if turns and turns[-1].segment.ordinal == part.segment.ordinal:
            turns[-1] = Turn(part.segment, turns[-1].text + part.text)
        else:
            turns.append(part)
    return turns
