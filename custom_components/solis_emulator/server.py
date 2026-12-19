"""A small Modbus TCP server on asyncio.

Implemented here rather than with pymodbus, so it cannot clash with the
pymodbus version Home Assistant ships, and so source-address checks,
logging and exception responses are entirely ours.

Function codes: 3 and 4 (same registers), 6, 16, 17 and 43/14.
"""

import asyncio
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum
import logging
import socket
import struct
from typing import Protocol

_LOGGER = logging.getLogger(__name__)

MAX_READ = 125
MAX_WRITE = 123
MBAP = struct.Struct(">HHHB")


class FunctionCode(IntEnum):
    """The function codes the server answers."""

    READ_HOLDING = 3
    READ_INPUT = 4
    WRITE_SINGLE = 6
    WRITE_MULTIPLE = 16
    REPORT_SERVER_ID = 17
    ENCAPSULATED = 43


MEI_DEVICE_ID = 14


class ExceptionCode(IntEnum):
    """Modbus exception codes."""

    ILLEGAL_FUNCTION = 1
    ILLEGAL_ADDRESS = 2
    ILLEGAL_VALUE = 3


class RegisterBank(Protocol):
    """What the server serves."""

    def read(self, address: int, count: int) -> list[int]:
        """Return `count` registers from `address`."""

    def write(self, address: int, values: list[int], peer: str) -> str:
        """Store a write from an allowed peer; return a status for the log."""

    @property
    def vendor(self) -> str:
        """FC43 object 0."""

    @property
    def model(self) -> str:
        """FC17 id and FC43 object 1."""

    @property
    def revision(self) -> str:
        """FC43 object 2."""


@dataclass(frozen=True, kw_only=True)
class AccessPolicy:
    """Who may do what."""

    writers: frozenset[str]
    readers: frozenset[str] = frozenset()  # empty: everyone
    unit_ids: frozenset[int] = frozenset()  # empty: every unit id

    def may_connect(self, ip: str) -> bool:
        """Readers and writers may connect."""
        return not self.readers or ip in self.readers or ip in self.writers

    def may_write(self, ip: str) -> bool:
        """Only listed writers may write."""
        return ip in self.writers

    def serves_unit(self, unit: int) -> bool:
        """Whether to answer requests for this unit id."""
        return not self.unit_ids or unit in self.unit_ids


@dataclass(frozen=True)
class RequestRecord:
    """One request, for the diagnostics."""

    timestamp: datetime
    ip: str
    unit: int
    function: int
    address: int | None
    count: int | None
    values: tuple[int, ...]
    status: str

    def as_dict(self) -> dict[str, object]:
        """For the diagnostics download."""
        return {
            "ts": self.timestamp.isoformat(),
            "ip": self.ip,
            "unit": self.unit,
            "fc": self.function,
            "address": self.address,
            "count": self.count,
            "values": list(self.values),
            "status": self.status,
        }


@dataclass
class RequestLog:
    """Recent requests, read ranges by frequency, refusals."""

    size: int = 200
    records: deque[RequestRecord] = field(init=False)
    ranges: Counter[str] = field(default_factory=Counter)
    unit_ids: Counter[int] = field(default_factory=Counter)
    last_range: str | None = None
    refused_writes: int = 0

    def __post_init__(self) -> None:
        """Bound the record buffer."""
        self.records = deque(maxlen=self.size)

    def add(self, record: RequestRecord) -> None:
        """Remember a request."""
        self.records.append(record)
        self.unit_ids[record.unit] += 1
        if (
            record.function in (FunctionCode.READ_HOLDING, FunctionCode.READ_INPUT)
            and record.address is not None
            and record.count
            and record.status == "ok"
        ):
            key = (
                f"FC{record.function} {record.address}-"
                f"{record.address + record.count - 1}"
            )
            self.ranges[key] += 1
            self.last_range = key

    def top_ranges(self, count: int) -> dict[str, int]:
        """The most read ranges."""
        return dict(self.ranges.most_common(count))


def normalize_ip(address: str) -> str:
    """Drop the IPv4-mapped IPv6 prefix."""
    return address.removeprefix("::ffff:")


class ModbusTcpServer:
    """Serve a register bank over Modbus TCP."""

    def __init__(
        self,
        bank: RegisterBank,
        policy: AccessPolicy,
        *,
        host: str | None = None,
        port: int = 502,
        log: RequestLog | None = None,
        on_change: Callable[[str], None] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Set the server up; start it with async_start."""
        self._bank = bank
        self.policy = policy
        self._host = host
        self._port = port
        self.log = log or RequestLog()
        self._on_change = on_change or (lambda _topic: None)
        self._now = now
        self._server: asyncio.Server | None = None
        self._connections: dict[asyncio.StreamWriter, str] = {}
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def port(self) -> int:
        """The port listened on (the real one if 0 was asked)."""
        if self._server is None or not self._server.sockets:
            return self._port
        # With port 0 every address family gets its own port: prefer IPv4.
        sockets = sorted(
            self._server.sockets, key=lambda sock: sock.family != socket.AF_INET
        )
        return sockets[0].getsockname()[1]

    @property
    def connected_ips(self) -> set[str]:
        """Peers with an open connection."""
        return set(self._connections.values())

    def is_connected(self, ips: Iterable[str]) -> bool:
        """Whether any of these addresses has a connection open."""
        return not self.connected_ips.isdisjoint(ips)

    async def async_start(self) -> None:
        """Listen. Raises OSError if the port cannot be bound."""
        self._server = await asyncio.start_server(
            self._async_handle, host=self._host, port=self._port, reuse_address=True
        )
        _LOGGER.info("Solis emulator listening on port %s", self.port)

    async def async_stop(self) -> None:
        """Stop listening and close every connection."""
        if self._server is not None:
            self._server.close()
        for writer in list(self._connections):
            writer.close()
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._server is not None:
            await self._server.wait_closed()
            self._server = None

    async def _async_handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        peer = writer.get_extra_info("peername")
        ip = normalize_ip(str(peer[0])) if peer else "unknown"
        if not self.policy.may_connect(ip):
            _LOGGER.warning("Refused connection from %s: not an allowed reader", ip)
            writer.close()
            if task is not None:
                self._tasks.discard(task)
            return

        self._connections[writer] = ip
        _LOGGER.debug("Client %s connected", ip)
        self._on_change("connection")
        try:
            while True:
                header = await reader.readexactly(MBAP.size)
                transaction, protocol, length, unit = MBAP.unpack(header)
                if protocol != 0 or not 2 <= length <= 254:
                    _LOGGER.warning(
                        "Closing %s: bad MBAP header %s", ip, header.hex(" ")
                    )
                    break
                pdu = await reader.readexactly(length - 1)
                response = self._handle_pdu(ip, unit, pdu)
                if response is None:
                    continue
                writer.write(
                    MBAP.pack(transaction, 0, len(response) + 1, unit) + response
                )
                await writer.drain()
        except asyncio.IncompleteReadError, ConnectionError:
            pass
        except asyncio.CancelledError:
            raise
        finally:
            self._connections.pop(writer, None)
            writer.close()
            _LOGGER.debug("Client %s disconnected", ip)
            self._on_change("connection")
            if task is not None:
                self._tasks.discard(task)

    # --- requests

    def _record(
        self,
        ip: str,
        unit: int,
        function: int,
        address: int | None,
        count: int | None,
        values: Iterable[int],
        status: str,
    ) -> None:
        self.log.add(
            RequestRecord(
                self._now(),
                ip,
                unit,
                function,
                address,
                count,
                tuple(values),
                status,
            )
        )

    def _handle_pdu(self, ip: str, unit: int, pdu: bytes) -> bytes | None:
        """Answer one request PDU; None sends nothing back."""
        if not pdu:
            return None
        function = pdu[0]
        if not self.policy.serves_unit(unit):
            _LOGGER.warning("Ignored request from %s for unit id %s", ip, unit)
            self._record(ip, unit, function, None, None, (), "unit_ignored")
            return None
        try:
            match function:
                case FunctionCode.READ_HOLDING | FunctionCode.READ_INPUT:
                    return self._read(ip, unit, function, pdu)
                case FunctionCode.WRITE_SINGLE:
                    return self._write_single(ip, unit, pdu)
                case FunctionCode.WRITE_MULTIPLE:
                    return self._write_multiple(ip, unit, pdu)
                case FunctionCode.REPORT_SERVER_ID:
                    self._record(ip, unit, function, None, None, (), "ok")
                    _LOGGER.debug("%s unit %s FC17", ip, unit)
                    model = self._bank.model.encode("ascii", "replace")
                    return bytes([function, len(model) + 1]) + model + b"\xff"
                case FunctionCode.ENCAPSULATED:
                    return self._device_identification(ip, unit, pdu)
        except _ModbusException as err:
            self._record(ip, unit, function, None, None, (), f"exception {err.code}")
            return bytes([function | 0x80, err.code])
        _LOGGER.warning("Unsupported function code %s from %s", function, ip)
        self._record(ip, unit, function, None, None, (), "unsupported")
        return bytes([function | 0x80, ExceptionCode.ILLEGAL_FUNCTION])

    def _read(self, ip: str, unit: int, function: int, pdu: bytes) -> bytes:
        if len(pdu) != 5:
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        address, count = struct.unpack(">HH", pdu[1:5])
        if not 1 <= count <= MAX_READ:
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        if address + count > 0x10000:
            raise _ModbusException(ExceptionCode.ILLEGAL_ADDRESS)
        values = self._bank.read(address, count)
        _LOGGER.debug("%s unit %s FC%s %s+%s", ip, unit, function, address, count)
        self._record(ip, unit, function, address, count, values, "ok")
        self._on_change("read")
        return bytes([function, count * 2]) + struct.pack(f">{count}H", *values)

    def _refuse_write(
        self, ip: str, unit: int, function: int, address: int, values: list[int]
    ) -> bytes:
        self.log.refused_writes += 1
        _LOGGER.warning(
            "Refused write from %s (not an allowed writer): FC%s %s = %s",
            ip,
            function,
            address,
            values,
        )
        self._record(ip, unit, function, address, len(values), values, "denied")
        self._on_change("refused")
        return bytes([function | 0x80, ExceptionCode.ILLEGAL_FUNCTION])

    def _write_single(self, ip: str, unit: int, pdu: bytes) -> bytes:
        if len(pdu) != 5:
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        address, value = struct.unpack(">HH", pdu[1:5])
        function = FunctionCode.WRITE_SINGLE
        if not self.policy.may_write(ip):
            return self._refuse_write(ip, unit, function, address, [value])
        status = self._bank.write(address, [value], ip)
        self._record(ip, unit, function, address, 1, (value,), status)
        return pdu

    def _write_multiple(self, ip: str, unit: int, pdu: bytes) -> bytes:
        if len(pdu) < 6:
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        address, count, byte_count = struct.unpack(">HHB", pdu[1:6])
        if (
            not 1 <= count <= MAX_WRITE
            or byte_count != count * 2
            or len(pdu) != 6 + byte_count
        ):
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        if address + count > 0x10000:
            raise _ModbusException(ExceptionCode.ILLEGAL_ADDRESS)
        values = list(struct.unpack(f">{count}H", pdu[6:]))
        function = FunctionCode.WRITE_MULTIPLE
        if not self.policy.may_write(ip):
            return self._refuse_write(ip, unit, function, address, values)
        status = self._bank.write(address, values, ip)
        self._record(ip, unit, function, address, count, values, status)
        return pdu[:5]

    def _device_identification(self, ip: str, unit: int, pdu: bytes) -> bytes:
        if len(pdu) < 4 or pdu[1] != MEI_DEVICE_ID:
            raise _ModbusException(ExceptionCode.ILLEGAL_FUNCTION)
        read_code, object_id = pdu[2], pdu[3]
        objects = {
            0: self._bank.vendor,
            1: self._bank.model,
            2: self._bank.revision,
        }
        if read_code == 4:  # one specific object
            if object_id not in objects:
                raise _ModbusException(ExceptionCode.ILLEGAL_ADDRESS)
            selected = {object_id: objects[object_id]}
        elif read_code in (1, 2, 3):
            selected = objects
        else:
            raise _ModbusException(ExceptionCode.ILLEGAL_VALUE)
        self._record(ip, unit, FunctionCode.ENCAPSULATED, object_id, None, (), "ok")
        _LOGGER.debug("%s unit %s FC43/14 code %s", ip, unit, read_code)
        body = bytearray(
            [FunctionCode.ENCAPSULATED, MEI_DEVICE_ID, read_code, 0x01, 0, 0]
        )
        body.append(len(selected))
        for key, text in selected.items():
            data = text.encode("ascii", "replace")
            body += bytes([key, len(data)]) + data
        return bytes(body)


class _ModbusException(Exception):
    def __init__(self, code: ExceptionCode) -> None:
        super().__init__(code)
        self.code = int(code)
