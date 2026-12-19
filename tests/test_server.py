"""The Modbus TCP server, spoken to by pymodbus."""

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

from pymodbus.client import AsyncModbusTcpClient
import pytest

from custom_components.solis_emulator.server import AccessPolicy, ModbusTcpServer


@dataclass
class Bank:
    """Registers equal their address' low 16 bits; writes are recorded."""

    writes: list[tuple[int, list[int], str]] = field(default_factory=list)
    vendor: str = "Ginlong"
    model: str = "Solis S6-EH1P"
    revision: str = "1.0"

    def read(self, address: int, count: int) -> list[int]:
        """Each register holds its own address."""
        return [(address + i) & 0xFFFF for i in range(count)]

    def write(self, address: int, values: list[int], peer: str) -> str:
        """Remember the write."""
        self.writes.append((address, values, peer))
        return "ok"


async def start(
    bank: Bank, writers: frozenset[str], unit_ids: frozenset[int] = frozenset()
) -> ModbusTcpServer:
    """A server on a random port."""
    server = ModbusTcpServer(
        bank, AccessPolicy(writers=writers, unit_ids=unit_ids), host="127.0.0.1", port=0
    )
    await server.async_start()
    return server


@pytest.fixture
async def bank_and_client(
    socket_enabled: None,
) -> AsyncGenerator[tuple[Bank, ModbusTcpServer, AsyncModbusTcpClient]]:
    """Server allowing 127.0.0.1 to write, and a client."""
    bank = Bank()
    server = await start(bank, frozenset({"127.0.0.1"}))
    client = AsyncModbusTcpClient("127.0.0.1", port=server.port, timeout=2, retries=0)
    assert await client.connect()
    yield bank, server, client
    client.close()
    await server.async_stop()


async def test_read_holding_and_input(bank_and_client) -> None:
    """FC3 and FC4 serve the same registers."""
    _bank, _server, client = bank_and_client
    holding = await client.read_holding_registers(33000, count=125, device_id=1)
    assert holding.registers == [(33000 + i) & 0xFFFF for i in range(125)]
    inputs = await client.read_input_registers(33139, count=2, device_id=7)
    assert inputs.registers == [33139, 33140]


async def raw_request(port: int, frame: bytes) -> bytes:
    """Send one frame, return the reply (pymodbus refuses bad requests itself)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(frame)
        await writer.drain()
        header = await reader.readexactly(7)
        length = int.from_bytes(header[4:6])
        return header + await reader.readexactly(length - 1)
    finally:
        writer.close()


async def test_read_too_many(bank_and_client) -> None:
    """126 registers is exception 3; the transaction id is echoed."""
    _bank, server, _client = bank_and_client
    reply = await raw_request(
        server.port, bytes.fromhex("1234 0000 0006 01 03 80E8 007E")
    )
    assert reply == bytes.fromhex("1234 0000 0003 01 83 03")


async def test_unknown_function(bank_and_client) -> None:
    """FC1 is exception 1."""
    _bank, server, _client = bank_and_client
    reply = await raw_request(
        server.port, bytes.fromhex("0001 0000 0006 01 01 0000 0001")
    )
    assert reply == bytes.fromhex("0001 0000 0003 01 81 01")


async def test_bad_write_length(bank_and_client) -> None:
    """FC16 with a byte count that does not match is exception 3."""
    bank, server, _client = bank_and_client
    reply = await raw_request(
        server.port, bytes.fromhex("0002 0000 0009 01 10 AC44 0002 02 0001")
    )
    assert reply == bytes.fromhex("0002 0000 0003 01 90 03")
    assert bank.writes == []


async def test_write_single_and_multiple(bank_and_client) -> None:
    """FC6 and FC16 from an allowed writer reach the bank."""
    bank, _server, client = bank_and_client
    assert not (await client.write_register(44100, 1)).isError()
    assert not (await client.write_registers(44105, [2, 0, 200])).isError()
    assert bank.writes == [
        (44100, [1], "127.0.0.1"),
        (44105, [2, 0, 200], "127.0.0.1"),
    ]


async def test_report_server_id(bank_and_client) -> None:
    """FC17 returns the model string."""
    _bank, _server, client = bank_and_client
    response = await client.report_device_id()
    assert not response.isError()
    # Server id, then the run indicator 0xFF.
    assert response.identifier == b"Solis S6-EH1P\xff"


async def test_device_information(bank_and_client) -> None:
    """FC43/14 basic objects."""
    _bank, _server, client = bank_and_client
    response = await client.read_device_information(read_code=1)
    assert not response.isError()
    assert response.information[0] == b"Ginlong"
    assert response.information[1] == b"Solis S6-EH1P"
    assert response.information[2] == b"1.0"


async def test_request_log(bank_and_client) -> None:
    """Reads are counted per range, unit ids per request."""
    _bank, server, client = bank_and_client
    await client.read_input_registers(33000, count=40, device_id=1)
    await client.read_input_registers(33000, count=40, device_id=1)
    await client.read_input_registers(33130, count=20, device_id=1)
    assert server.log.top_ranges(5) == {"FC4 33000-33039": 2, "FC4 33130-33149": 1}
    assert server.log.last_range == "FC4 33130-33149"
    assert server.log.unit_ids[1] == 3
    assert server.is_connected({"127.0.0.1"})


async def test_write_refused_from_other_ip(socket_enabled: None) -> None:
    """Not an allowed writer: exception 1, counted, nothing stored."""
    bank = Bank()
    server = await start(bank, frozenset({"192.168.1.161"}))
    client = AsyncModbusTcpClient("127.0.0.1", port=server.port, timeout=2, retries=0)
    assert await client.connect()
    try:
        response = await client.write_register(44100, 1)
        assert response.isError()
        assert response.exception_code == 1
        response = await client.write_registers(44100, [1, 5])
        assert response.exception_code == 1
        assert bank.writes == []
        assert server.log.refused_writes == 2
        # Reading is still allowed.
        assert not (await client.read_holding_registers(44100)).isError()
    finally:
        client.close()
        await server.async_stop()


async def test_unit_id_filter(socket_enabled: None) -> None:
    """Requests for other unit ids get no answer."""
    bank = Bank()
    server = await start(bank, frozenset({"127.0.0.1"}), frozenset({1}))
    client = AsyncModbusTcpClient("127.0.0.1", port=server.port, timeout=0.5, retries=0)
    assert await client.connect()
    try:
        assert not (await client.read_holding_registers(1, device_id=1)).isError()
        with pytest.raises(Exception):  # noqa: B017 - pymodbus times out
            await client.read_holding_registers(1, device_id=2)
        assert server.log.records[-1].status == "unit_ignored"
    finally:
        client.close()
        await server.async_stop()


async def test_stop_closes_connections(socket_enabled: None) -> None:
    """Stopping drops clients and frees the port."""
    bank = Bank()
    server = await start(bank, frozenset())
    client = AsyncModbusTcpClient("127.0.0.1", port=server.port, timeout=1, retries=0)
    assert await client.connect()
    await client.read_holding_registers(1)
    await server.async_stop()
    assert server.connected_ips == set()
    client.close()
