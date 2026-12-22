import pytest

from app.chunking import Chunk, estimate_tokens, split_into_chunks
from app.schemas import Segment


def make_segments(*texts: str, seconds_apart: int = 5) -> list[Segment]:
    return [
        Segment(
            segment_id=f"garden-club-01:{ordinal:05}",
            ordinal=ordinal,
            timestamp=f"00:{(ordinal - 1) * seconds_apart // 60:02}:"
            f"{(ordinal - 1) * seconds_apart % 60:02}",
            start_seconds=(ordinal - 1) * seconds_apart,
            speaker=("Ana Lima", "Bo Chen")[ordinal % 2],
            text=text,
        )
        for ordinal, text in enumerate(texts, start=1)
    ]


def ranges(chunks: list[Chunk]) -> list[tuple[int, int]]:
    return [(chunk.first, chunk.last) for chunk in chunks]


def test_a_short_transcript_is_one_chunk() -> None:
    [chunk] = split_into_chunks(make_segments("Hello.", "Hi."), 1500, 18)

    assert chunk.render() == "1 | 00:00:00 | Bo Chen | Hello.\n2 | 00:00:05 | Ana Lima | Hi."


def test_no_segments_give_no_chunks() -> None:
    assert split_into_chunks([], 1500, 18) == []


def test_chunks_overlap_in_order_with_whole_turns_and_within_the_limit() -> None:
    segments = make_segments(*(f"Sentence number {n} about roses and soil." for n in range(200)))

    chunks = split_into_chunks(segments, target_tokens=400, overlap_percent=18)

    assert chunks[0].first == 1
    assert chunks[-1].last == 200
    for chunk in chunks:
        assert estimate_tokens(chunk.render()) <= 400
        assert all(turn.text == turn.segment.text for turn in chunk.turns)
    for previous, following in zip(chunks, chunks[1:], strict=False):
        repeated = [t.render() for t in following.turns if t.segment.ordinal <= previous.last]
        share = estimate_tokens("\n".join(repeated)) / 400
        assert 0.12 <= share <= 0.18, "as close to 18% as whole turns allow"


def test_a_very_long_turn_is_split_without_losing_text_or_identity() -> None:
    long_text = " ".join(f"word{n}" for n in range(3000)) + "  end "
    segments = make_segments("Before.", long_text, "After.")

    chunks = split_into_chunks(segments, target_tokens=400, overlap_percent=18)

    assert all(estimate_tokens(chunk.render()) <= 400 for chunk in chunks)
    pieces = [t.text for chunk in chunks for t in chunk.turns if t.segment.ordinal == 2]
    assert all(piece in long_text for piece in pieces), "every piece can still be quoted literally"
    rebuilt = pieces[0]
    for piece in pieces[1:]:
        shared = next(n for n in range(len(piece), 0, -1) if rebuilt.endswith(piece[:n]))
        rebuilt += piece[shared:]
    assert rebuilt == long_text


@pytest.mark.parametrize("text", ["x" * 9000, "\U0001f600" * 3000])
def test_text_without_spaces_still_respects_the_limit(text: str) -> None:
    chunks = split_into_chunks(make_segments(text), target_tokens=300, overlap_percent=0)

    assert all(estimate_tokens(chunk.render()) <= 300 for chunk in chunks)
    assert "".join(turn.text for chunk in chunks for turn in chunk.turns) == text


@pytest.mark.parametrize("overlap", [0, 18, 50])
def test_chunking_always_finishes_and_covers_every_segment(overlap: int) -> None:
    segments = make_segments(*("word " * (n * 7 % 90 + 1) for n in range(120)))

    chunks = split_into_chunks(segments, target_tokens=200, overlap_percent=overlap)

    covered = {turn.segment.ordinal for chunk in chunks for turn in chunk.turns}
    assert covered == set(range(1, 121))
    assert ranges(chunks) == sorted(ranges(chunks))


def test_turns_in_the_same_second_stay_apart() -> None:
    segments = make_segments("Yes.", "Yes.", seconds_apart=0)

    assert split_into_chunks(segments, 1500, 18)[0].render().splitlines() == [
        "1 | 00:00:00 | Bo Chen | Yes.",
        "2 | 00:00:00 | Ana Lima | Yes.",
    ]
