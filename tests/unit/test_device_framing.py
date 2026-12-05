"""Phone-link frame refusals, from the case file the phone's OpaqueTlsFramesTest reads too."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gofer.devices.framing import (
    MAX_CHUNK,
    MAX_RECORD,
    MAX_REORDER,
    Frame,
    FrameError,
    OrderedFrames,
    Records,
)

CASES = json.loads(
    (
        Path(__file__).parents[2] / "mobile/android/protocol/probes/frame-cases/frames.json"
    ).read_text(encoding="utf-8")
)
SESSION = CASES["valid"]["session_id"]
DIRECTION = CASES["valid"]["direction"]


def test_the_valid_case_decodes() -> None:
    valid = CASES["valid"]
    frame = Frame.decode(valid["frame"].encode())
    assert frame == Frame(
        valid["session_id"],
        valid["mode"],
        valid["direction"],
        valid["index"],
        bytes.fromhex(valid["body_hex"]),
    )
    assert frame.encode() == valid["frame"].encode()


@pytest.mark.parametrize("case", CASES["invalid"], ids=lambda case: case["why"])
def test_each_invalid_case_is_refused_with_its_code(case: dict[str, str]) -> None:
    with pytest.raises(FrameError) as raised:
        Frame.decode(case["frame"].encode())
    assert str(raised.value) == case["error"]


def test_the_case_file_names_every_frame_refusal() -> None:
    codes = {case["error"] for case in CASES["invalid"]}
    assert codes == {
        "frame_fields",
        "frame_version",
        "frame_session",
        "frame_mode",
        "frame_direction",
        "frame_index",
        "frame_base64",
        "frame_chunk_limit",
        "json_size_limit",
    }


def frame(index: int, body: bytes) -> bytes:
    return Frame(SESSION, "resume", DIRECTION, index, body).encode()


def test_a_frame_past_the_reorder_window_is_refused_and_closes_the_receiver() -> None:
    receiver = OrderedFrames(SESSION, "resume", DIRECTION)
    full = bytes(MAX_CHUNK)
    # expected stays 0: the 32 full frames at 1..32 are all buffered, 65536 bytes in total.
    for index in range(1, MAX_REORDER + 1):
        assert receiver.accept(frame(index, full), now=0.0) == b""
    with pytest.raises(FrameError) as raised:
        receiver.accept(frame(MAX_REORDER + 1, b"\x01"), now=0.0)
    assert str(raised.value) == "reorder_limit"
    with pytest.raises(FrameError) as closed:
        receiver.accept(frame(0, b"\x01"), now=0.0)
    assert str(closed.value) == "session_closed"


def test_a_record_buffer_overflow_is_refused_and_closes_the_parser() -> None:
    records = Records()
    # A length header promising a full record, so the bytes wait in the buffer.
    assert records.feed(MAX_RECORD.to_bytes(4, "big")) == []
    with pytest.raises(FrameError) as raised:
        records.feed(bytes(2 * (MAX_RECORD + 4) - 3))
    assert str(raised.value) == "record_buffer_limit"
    with pytest.raises(FrameError) as closed:
        records.feed(b"")
    assert str(closed.value) == "session_closed"
