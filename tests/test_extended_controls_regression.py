"""Regression coverage for extended settings and serialized BLE writes."""
import asyncio
import logging
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.cosori_kettle_ble.cosori_kettle.client import (
    CosoriKettleBLEClient,
)
from custom_components.cosori_kettle_ble.cosori_kettle.protocol import (
    MODE_BOIL,
    MODE_HEAT,
    parse_extended_status,
    parse_frames,
)


@pytest.mark.parametrize("version", [0, 1])
@pytest.mark.parametrize("flag", [0, 1, 2])
def test_extended_status_settings(version, flag):
    """An unknown or legacy flag is not equivalent to a disabled setting."""
    payload = bytearray(29)
    payload[:4] = bytes([version, 0x40, 0x40, 0])
    payload[7:9] = bytes([100, 180])
    payload[10:14] = bytes.fromhex("84032c01")
    payload[23:29] = bytes([flag, 0x08, 0x07, 1, flag, flag])
    status = parse_extended_status(bytes(payload))
    expected = bool(flag) if version == 1 and flag in (0, 1) else None
    assert status.valid
    assert status.configured_hold_time == 900
    assert status.remaining_hold_time == 300
    assert status.baby_formula_enabled is True
    assert status.always_hold_enabled is expected
    assert status.maintain_hold_enabled is expected
    assert status.sound_enabled is expected
    assert status.always_hold_duration == (1800 if version == 1 else None)
    assert not parse_extended_status(bytes(payload[:28])).valid


@pytest.fixture
def client():
    """Use the real client without connecting to Bluetooth hardware."""
    return CosoriKettleBLEClient(Mock(), registration_key=bytes(range(16)))


@pytest.mark.asyncio
@pytest.mark.parametrize("method,args,expected", [
    ("send_set_maintain_hold", (True,), "01f6a30001"),
    ("send_set_maintain_hold", (False,), "01f6a30000"),
    ("send_set_sound", (True,), "0112a00001"),
    ("send_set_sound", (False,), "0112a00000"),
    ("send_set_hold_time", (900,), "01f2a30000018403"),
    ("send_set_always_hold", (True, 1800), "01f2a30001010807"),
    ("send_set_always_hold", (False, 65535), "01f2a30001000000"),
])
async def test_setting_command_payload(client, method, args, expected):
    payload = bytes.fromhex(expected)
    client.send_frame = AsyncMock(return_value=payload[:4])
    await getattr(client, method)(*args)
    assert client.send_frame.await_args.args[0].payload == payload


@pytest.mark.asyncio
@pytest.mark.parametrize("version,expected", [(0, "03 84"), (1, "84 03")])
async def test_heating_duration_byte_order(client, version, expected):
    client.set_protocol_version(version)
    client.send_frame = AsyncMock()
    await client.send_set_mode(MODE_BOIL, 212, 900)
    payload = client.send_frame.await_args.args[0].payload
    assert payload == bytes([version, 0xF0, 0xA3, 0, 4, 212, 1]) + bytes.fromhex(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,temp,hold", [
    (255, 180, 0), (MODE_HEAT, 180, 0), (True, 180, 0),
    (MODE_BOIL, 103, 0), (MODE_BOIL, 213, 0),
    (MODE_BOIL, 180.5, 0), (MODE_BOIL, 180, -1),
    (MODE_BOIL, 180, 3601),
])
async def test_invalid_heating_request_does_not_send(client, mode, temp, hold):
    client.send_frame = AsyncMock()
    with pytest.raises(ValueError):
        await client.send_set_mode(mode, temp, hold)
    client.send_frame.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [0, 299, 3601, True, 1800.0])
async def test_invalid_always_hold_duration_does_not_send(client, seconds):
    client.send_frame = AsyncMock()
    with pytest.raises(ValueError):
        await client.send_set_always_hold(True, seconds)
    client.send_frame.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_mode_and_new_setting_guards(client):
    client.set_protocol_version(0)
    client.send_frame = AsyncMock()
    for method, args in [
        (client.send_set_sound, (True,)),
        (client.send_set_maintain_hold, (True,)),
        (client.send_set_always_hold, (True, 1800)),
    ]:
        with pytest.raises(ValueError):
            await method(*args)
    client.send_frame.assert_not_awaited()
    await client.send_set_mode(MODE_HEAT, 180, 0)
    assert client.send_frame.await_args.args[0].payload[4] == MODE_HEAT


def attach_transport(client, acknowledge=True):
    """Reassemble outgoing chunks and optionally deliver matching ACKs."""
    frames = []
    buffer = bytearray()

    async def write(_characteristic, chunk, **_kwargs):
        buffer.extend(chunk)
        parsed, consumed = parse_frames(buffer)
        del buffer[:consumed]
        for frame in parsed:
            frames.append(frame)
            if acknowledge:
                client._handle_ack(frame.seq, frame.payload[:4])
        await asyncio.sleep(0)

    client._connected = True
    client._client = Mock(is_connected=True, write_gatt_char=AsyncMock(side_effect=write))
    return frames


@pytest.mark.asyncio
async def test_concurrent_writes_allocate_unique_sequences_and_wrap(client):
    frames = attach_transport(client)
    client._tx_seq = 255
    await asyncio.gather(client.send_stop(), client.send_stop(), client.send_stop())
    assert [frame.seq for frame in frames] == [255, 0, 1]
    assert not client._pending_ack


@pytest.mark.asyncio
async def test_timeout_consumes_sequence(client):
    frames = attach_transport(client, acknowledge=False)
    client._ack_timeout = 0.01
    for _ in range(2):
        with pytest.raises(asyncio.TimeoutError):
            await client.send_stop()
        assert not client._pending_ack
    assert [frame.seq for frame in frames] == [0, 1]


@pytest.mark.asyncio
@pytest.mark.parametrize("method", ["send_register", "send_hello"])
async def test_authentication_logs_do_not_expose_key(client, method, caplog):
    frames = attach_transport(client, acknowledge=False)
    client._ack_timeout = 0.01
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(asyncio.TimeoutError):
            await getattr(client, method)()
    assert frames
    key = bytes(range(16)).hex()
    assert key not in caplog.text
    assert key.encode("ascii").hex() not in caplog.text
    # Test individual chunk fragments as well as the entire key.
    for call in client._client.write_gatt_char.await_args_list:
        assert call.args[1].hex() not in caplog.text
    assert "redacted" in caplog.text
