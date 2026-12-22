"""Read the emulator the way the Tibber Bridge does, and decode the values.

Read only: the same blocks as the bridge's telemetry table (FC4 input registers,
FC3 44100-44116, unit 1), plus the identity and 43483-43488 that Tibber reads
when pairing and once an hour. Needs pymodbus 3.13:

    pip install "pymodbus==3.13.1"
    python tibber_read.py 192.168.1.80
    python tibber_read.py 192.168.1.80 --loop 10
"""

import argparse
import time

from pymodbus.client import ModbusTcpClient

UNIT = 1

# The bridge's telemetry table (mb_param_list): start, count, function code.
TELEMETRY = (
    (33057, 2, 4),
    (34753, 4, 4),
    (34391, 3, 4),
    (33070, 26, 4),
    (33121, 1, 4),
    (33135, 17, 4),
    (33263, 2, 4),
    (34621, 2, 4),
    (34504, 1, 4),
    (44100, 17, 3),
)
# Read when pairing (identity) and hourly (43483-43488); 33021 and 33067-33069
# for the firmware and nominal power.
EXTRA = (
    (35000, 1, 4),
    (33000, 22, 4),
    (33067, 3, 4),
    (43483, 6, 4),
)

MODES = {
    1: "stand-by",
    2: "batterij laden/ontladen",
    3: "PCC",
    4: "AC-poort",
    5: "eigen verbruik",
    6: "teruglevering",
}


def s16(value: int) -> int:
    """Signed 16-bit."""
    return value - 0x10000 if value & 0x8000 else value


def u32(high: int, low: int) -> int:
    """Unsigned 32-bit, high word first."""
    return (high << 16) | low


def s32(high: int, low: int) -> int:
    """Signed 32-bit, high word first."""
    value = u32(high, low)
    return value - 0x100000000 if value & 0x80000000 else value


def read_all(client: ModbusTcpClient) -> dict[int, int]:
    """Read every block; a failed block is reported and skipped."""
    regs: dict[int, int] = {}
    for start, count, fc in TELEMETRY + EXTRA:
        if fc == 4:
            response = client.read_input_registers(start, count=count, device_id=UNIT)
        else:
            response = client.read_holding_registers(start, count=count, device_id=UNIT)
        if response.isError():
            print(f"FC{fc} {start}-{start + count - 1}: fout {response}")
            continue
        for offset, value in enumerate(response.registers):
            regs[start + offset] = value
    return regs


def ascii_text(regs: dict[int, int], start: int, count: int) -> str:
    """ASCII from registers, two characters per register."""
    raw = b"".join(regs.get(start + i, 0).to_bytes(2, "big") for i in range(count))
    return raw.rstrip(b"\x00").decode("ascii", "replace")


def show(regs: dict[int, int]) -> None:
    """Print the decoded values."""
    r = regs.get

    def line(address: str, text: str) -> None:
        print(f"  {address:<13} {text}")

    print(time.strftime("%H:%M:%S"))
    print("Identiteit")
    line("35000", f"modelcode {r(35000, 0)} (0x{r(35000, 0):04X})")
    line("33004-33019", f"serienummer {ascii_text(regs, 33004, 16)!r}")
    line(
        "33001/02/21/69",
        f"firmware DSP {r(33001, 0):02X}{r(33021, 0):02X}"
        f" HMI {r(33002, 0):02X}{r(33069, 0):02X}",
    )
    line("33067", f"nominaal {r(33067, 0) * 10} VA")

    print("Metingen")
    line("33057-33058", f"PV {u32(r(33057, 0), r(33058, 0))} W")
    line("33121", f"status 0x{r(33121, 0):04X} (bit 0 = normaal bedrijf)")
    line("33135", f"richting {r(33135, 0)} (0 = laden, 1 = ontladen)")
    line("33139/33140", f"SOC {r(33139, 0)} %, SOH {r(33140, 0)} %")
    line("33141", f"batterijspanning {r(33141, 0) / 100:.2f} V")
    line("33146-33147", f"huisverbruik {u32(r(33146, 0), r(33147, 0))} W")
    line(
        "33149-33150",
        f"batterijvermogen {s32(r(33149, 0), r(33150, 0))} W"
        " (met teken: + laden / - ontladen)",
    )
    line("33151", f"AC-netpoort hoog woord {r(33151, 0)}")
    line(
        "33263-33264",
        f"net {s32(r(33263, 0), r(33264, 0))} W (+ teruglevering / - afname)",
    )
    line("34621-34622", f"netgekoppelde omvormer {s32(r(34621, 0), r(34622, 0))} W")
    line(
        "34753-34756",
        f"lokaal PV {s32(r(34753, 0), r(34754, 0))} W, "
        f"batterij {s32(r(34755, 0), r(34756, 0))} W",
    )
    line(
        "34391-34393",
        "Smart Port "
        + " / ".join(f"{s16(r(a, 0)) * 10} W" for a in (34391, 34392, 34393)),
    )
    line(
        "33073/33094/95",
        f"netspanning {r(33073, 0) / 10:.1f} V, {r(33094, 0) / 100:.2f} Hz, "
        f"omvormerstatus 0x{r(33095, 0):04X}",
    )
    line(
        "43483-43488",
        " ".join(str(r(a, 0)) for a in range(43483, 43489)),
    )

    print("Remote Dispatch")
    line("34504", f"status 0x{r(34504, 0):04X} (2 = actief, 0 = uit)")
    mode = r(44105, 0)
    flags = r(44108, 0)
    line(
        "44100-44101",
        f"aan {r(44100, 0)}, failsafe {r(44101, 0)} min (resterend als aan)",
    )
    line(
        "44102-44104",
        f"limieten {r(44102, 0)}, import {r(44103, 0)}, export {r(44104, 0)} (x 100 W)",
    )
    line("44105", f"modus {mode} ({MODES.get(mode, 'onbekend')})")
    line(
        "44106-44107",
        f"vermogen {s32(r(44106, 0), r(44107, 0)) * 10} W (+ laden / - ontladen)",
    )
    line(
        "44108",
        f"vlaggen 0x{flags:04X}: netladen {(flags >> 4) & 3}, "
        f"ontladen blokkeren {(flags >> 10) & 3} (1 = aan/toegestaan, 2 = uit)",
    )
    line(
        "44109-44112",
        f"SOC {r(44109, 0)}-{r(44110, 0)} %, reserve "
        f"{r(44111, 0)} %, PV-limiet {r(44112, 0) / 100:.2f} %",
    )
    line("44113-44116", " ".join(str(r(a, 0)) for a in range(44113, 44117)))
    print()


def main() -> None:
    """Read once, or every --loop seconds."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("host", help="IP of Home Assistant (the emulator)")
    parser.add_argument("--port", type=int, default=502)
    parser.add_argument("--loop", type=float, help="repeat every N seconds")
    args = parser.parse_args()

    client = ModbusTcpClient(args.host, port=args.port, timeout=3)
    if not client.connect():
        raise SystemExit(f"Geen verbinding met {args.host}:{args.port}")
    try:
        while True:
            show(read_all(client))
            if not args.loop:
                break
            time.sleep(args.loop)
    except KeyboardInterrupt:
        pass
    finally:
        client.close()


if __name__ == "__main__":
    main()
