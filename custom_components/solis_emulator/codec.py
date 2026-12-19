"""Encode values into 16-bit Modbus registers.

32-bit values are sent high word first, signed values as two's complement.
Every encoder rounds and clamps into its type's range instead of wrapping.
"""

from collections.abc import Sequence


def _round(value: float | None) -> int:
    """Round half away from zero; None counts as 0."""
    if value is None:
        return 0
    return int(value + 0.5) if value >= 0 else -int(-value + 0.5)


def u16(value: float | None) -> int:
    """Encode an unsigned 16-bit register."""
    return max(0, min(0xFFFF, _round(value)))


def s16(value: float | None) -> int:
    """Encode a signed 16-bit register."""
    return max(-0x8000, min(0x7FFF, _round(value))) & 0xFFFF


def u32(value: float | None) -> tuple[int, int]:
    """Encode an unsigned 32-bit value as (high word, low word)."""
    number = max(0, min(0xFFFFFFFF, _round(value)))
    return number >> 16, number & 0xFFFF


def s32(value: float | None) -> tuple[int, int]:
    """Encode a signed 32-bit value as (high word, low word)."""
    number = max(-0x80000000, min(0x7FFFFFFF, _round(value))) & 0xFFFFFFFF
    return number >> 16, number & 0xFFFF


def decode_s16(word: int) -> int:
    """Decode a signed 16-bit register."""
    return word - 0x10000 if word & 0x8000 else word


def decode_u32(high: int, low: int) -> int:
    """Decode an unsigned 32-bit value from (high word, low word)."""
    return (high << 16) | low


def decode_s32(high: int, low: int) -> int:
    """Decode a signed 32-bit value from (high word, low word)."""
    number = decode_u32(high, low)
    return number - 0x100000000 if number & 0x80000000 else number


def ascii_words(text: str, count: int) -> list[int]:
    """Encode text as `count` registers, two characters each, NUL padded."""
    data = text.encode("ascii", "replace")[: count * 2].ljust(count * 2, b"\0")
    return [(data[i] << 8) | data[i + 1] for i in range(0, count * 2, 2)]


def parse_model_code(text: str | int) -> int:
    """Read a model code written as hex ('0x2090') or decimal ('2030')."""
    if isinstance(text, int):
        number = text
    else:
        cleaned = text.strip().lower()
        number = int(cleaned, 16) if cleaned.startswith("0x") else int(cleaned)
    if not 0 <= number <= 0xFFFF:
        raise ValueError(f"model code {text!r} is not a 16-bit value")
    return number


def words(values: Sequence[int]) -> str:
    """Format registers for a log line."""
    return " ".join(f"{value:04X}" for value in values)
