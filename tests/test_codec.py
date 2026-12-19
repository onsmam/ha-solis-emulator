"""Register encoding."""

import pytest

from custom_components.solis_emulator.codec import (
    ascii_words,
    decode_s16,
    decode_s32,
    parse_model_code,
    s16,
    s32,
    u16,
    u32,
)


def test_u16_clamps_and_rounds() -> None:
    """Out of range clamps; halves round away from zero."""
    assert u16(None) == 0
    assert u16(-5) == 0
    assert u16(70000) == 0xFFFF
    assert u16(12.5) == 13
    assert u16(12.4) == 12


def test_s16_twos_complement() -> None:
    """Negative values are two's complement."""
    assert s16(-1) == 0xFFFF
    assert s16(-214) == 0x10000 - 214
    assert decode_s16(s16(-214)) == -214
    assert s16(-40000) == 0x8000


def test_u32_high_word_first() -> None:
    """32-bit values are sent high word first."""
    assert u32(0x12345678) == (0x1234, 0x5678)
    assert u32(70000) == (1, 70000 - 65536)
    assert u32(-1) == (0, 0)


@pytest.mark.parametrize("value", [0, 1, -1, 3680, -3680, 2**31 - 1, -(2**31)])
def test_s32_round_trip(value: int) -> None:
    """Signed 32-bit values survive encoding."""
    assert decode_s32(*s32(value)) == value


def test_s32_negative_words() -> None:
    """-1000 W is FFFF FC18."""
    assert s32(-1000) == (0xFFFF, 0xFC18)


def test_ascii_words() -> None:
    """Two characters per register, NUL padded."""
    assert ascii_words("ABC", 3) == [0x4142, 0x4300, 0x0000]


@pytest.mark.parametrize(
    ("text", "value"),
    [("0x2090", 0x2090), ("0X2091", 0x2091), ("2030", 2030), (" 0x2030 ", 0x2030)],
)
def test_parse_model_code(text: str, value: int) -> None:
    """Hex with 0x, otherwise decimal."""
    assert parse_model_code(text) == value


@pytest.mark.parametrize("text", ["0x10000", "-1", "abc"])
def test_parse_model_code_invalid(text: str) -> None:
    """Not a 16-bit number."""
    with pytest.raises(ValueError):
        parse_model_code(text)
