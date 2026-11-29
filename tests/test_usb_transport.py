"""Unit tests for the cross-platform libusb/pyusb ISO 15740 PTP transport."""

from __future__ import annotations

import errno
import queue
import struct
import time
from typing import Any

import pytest

from lupine import CameraEvent, DisconnectedError, LupineCamera
from lupine.protocol.opcodes import (
    EC_SONY_OBJECT_ADDED,
    EC_SONY_OBJECT_REMOVED,
    EC_SONY_PROPERTY_CHANGED,
    OC_SDIO_CONNECT,
    OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO,
    OC_SDIO_GET_EXT_DEVICE_INFO,
    OC_SDIO_SET_EXT_DEVICE_PROP_VALUE,
    PTP_RC_ACCESS_DENIED,
    PTP_RC_OK,
)
from lupine.transport.mock import MockPTPTransport
from lupine.transport.usb import (
    OC_CLOSE_SESSION,
    OC_GET_DEVICE_INFO,
    OC_OPEN_SESSION,
    PTP_CONTAINER_COMMAND,
    PTP_CONTAINER_DATA,
    PTP_CONTAINER_EVENT,
    PTP_CONTAINER_RESPONSE,
    PTP_RC_SESSION_ALREADY_OPEN,
    USB_CLASS_STILL_IMAGE,
    USB_PROTOCOL_PTP,
    USB_SUBCLASS_STILL_IMAGE,
    USBPTPTransport,
    decode_ptp_event_container,
    pack_ptp_container,
    parse_ptp_device_info,
    unpack_ptp_header,
)


def _pack_ptp_string(text: str) -> bytes:
    if not text:
        return b"\x00"
    full = text + "\x00"
    return bytes([len(full)]) + full.encode("utf-16le")


def _pack_ptp_u16_array(vals: list[int]) -> bytes:
    return struct.pack("<I" + "H" * len(vals), len(vals), *vals)


def _build_device_info_blob(
    ops: list[int] | None = None,
    manufacturer: str = "Sony Corporation",
    model: str = "ILCE-7M3",
    device_version: str = "ILCE-7M3 v4.01",
    serial_number: str = "0000000000000000MOCK7M3",
) -> bytes:
    ops = ops if ops is not None else [0x1001, 0x1002, 0x1003, 0x1008, 0x1009, 0x9201, 0x9202, 0x9205, 0x9207, 0x9209]
    return b"".join(
        [
            struct.pack("<HIH", 100, 0x00000011, 100),
            _pack_ptp_string("Sony Corporation"),
            struct.pack("<H", 0),
            _pack_ptp_u16_array(ops),
            _pack_ptp_u16_array([0xC201, 0xC202, 0xC203]),
            _pack_ptp_u16_array([]),
            _pack_ptp_u16_array([]),
            _pack_ptp_u16_array([0x3801, 0xB101]),
            _pack_ptp_string(manufacturer),
            _pack_ptp_string(model),
            _pack_ptp_string(device_version),
            _pack_ptp_string(serial_number),
        ]
    )


class _FakeTimeoutError(Exception):
    errno = errno.ETIMEDOUT


class _FakeDisconnectError(Exception):
    errno = errno.ENODEV


class _FakeEndpoint:
    def __init__(self, addr: int, attrs: int, max_pkt: int, handler):
        self.bEndpointAddress = addr
        self.bmAttributes = attrs
        self.wMaxPacketSize = max_pkt
        self._handler = handler

    def write(self, data: bytes, timeout: int = 1000) -> int:
        return self._handler("write", bytes(data), timeout)

    def read(self, size: int, timeout: int = 1000) -> bytes:
        return self._handler("read", size, timeout)


class _FakeInterface:
    bInterfaceNumber = 0
    bInterfaceClass = USB_CLASS_STILL_IMAGE
    bInterfaceSubClass = USB_SUBCLASS_STILL_IMAGE
    bInterfaceProtocol = USB_PROTOCOL_PTP

    def __init__(self, endpoints: list[_FakeEndpoint]):
        self._endpoints = endpoints

    def __iter__(self):
        return iter(self._endpoints)


class _FakeUSBDevice:
    """In-memory USB Still Image device speaking ISO 15740 PTP over bulk/interrupt endpoints."""

    idVendor = 0x054C
    idProduct = 0x0C34
    bus = 1
    address = 2

    def __init__(
        self,
        mock_backend: MockPTPTransport,
        max_pkt: int = 512,
        stale_session: bool = False,
        send_zlp_on_exact_multiple: bool = True,
    ):
        self.mock = mock_backend
        self.mock.open()
        self.max_pkt = max_pkt
        self.stale_session = stale_session
        self.send_zlp_on_exact_multiple = send_zlp_on_exact_multiple
        self.session_open = stale_session
        self.out_packets: list[bytes] = []
        self._in_queue: list[bytes] = []
        self._int_queue: queue.Queue[Any] = queue.Queue()
        self._pending_write: tuple[int, int, list[int]] | None = None
        self._pending_write_buf = bytearray()
        self.force_access_denied_once = False

        self.ep_out = _FakeEndpoint(0x02, 0x02, max_pkt, self._handle_out)
        self.ep_in = _FakeEndpoint(0x81, 0x02, max_pkt, self._handle_in)
        self.ep_int = _FakeEndpoint(0x83, 0x03, 64, self._handle_int)
        self._intf = _FakeInterface([self.ep_out, self.ep_in, self.ep_int])

    def get_active_configuration(self):
        return [self._intf]

    def push_interrupt_event(self, event_code: int, params: list[int] | None = None) -> None:
        pkt = pack_ptp_container(PTP_CONTAINER_EVENT, event_code, 0, params=params or [])
        self._int_queue.put(pkt)

    def push_interrupt_disconnect(self) -> None:
        self._int_queue.put(_FakeDisconnectError("No such device"))

    def _enqueue_bulk_in(self, blob: bytes) -> None:
        # Split into USB max_pkt-sized frames to realistically test multi-read reassembly
        if not blob:
            self._in_queue.append(b"")
            return
        for i in range(0, len(blob), self.max_pkt):
            self._in_queue.append(blob[i : i + self.max_pkt])
        if self.send_zlp_on_exact_multiple and len(blob) % self.max_pkt == 0:
            self._in_queue.append(b"")

    def _handle_out(self, op: str, data: bytes, _timeout: int) -> int:
        assert op == "write"
        self.out_packets.append(data)
        if not data:
            return 0  # ZLP

        if self._pending_write is not None:
            opcode, tx_id, params = self._pending_write
            self._pending_write_buf.extend(data)
            total_len, ctype, _code, _rx_tx = unpack_ptp_header(bytes(self._pending_write_buf[:12]))
            assert ctype == PTP_CONTAINER_DATA
            if len(self._pending_write_buf) >= total_len:
                payload = bytes(self._pending_write_buf[12:total_len])
                self._pending_write = None
                self._pending_write_buf.clear()
                rc, rparams = self.mock.write_command(opcode, payload, params)
                self._enqueue_bulk_in(
                    pack_ptp_container(PTP_CONTAINER_RESPONSE, rc, tx_id, params=rparams)
                )
            return len(data)

        total_len, ctype, opcode, tx_id = unpack_ptp_header(data[:12])
        assert ctype == PTP_CONTAINER_COMMAND
        n_params = (total_len - 12) // 4
        params = list(struct.unpack_from(f"<{n_params}I", data, 12)) if n_params else []

        if opcode == OC_OPEN_SESSION:
            if self.session_open:
                self._enqueue_bulk_in(
                    pack_ptp_container(PTP_CONTAINER_RESPONSE, PTP_RC_SESSION_ALREADY_OPEN, tx_id)
                )
            else:
                self.session_open = True
                self._enqueue_bulk_in(pack_ptp_container(PTP_CONTAINER_RESPONSE, PTP_RC_OK, tx_id))
        elif opcode == OC_CLOSE_SESSION:
            self.session_open = False
            self._enqueue_bulk_in(pack_ptp_container(PTP_CONTAINER_RESPONSE, PTP_RC_OK, tx_id))
        elif opcode == OC_GET_DEVICE_INFO:
            blob = _build_device_info_blob()
            self._enqueue_bulk_in(pack_ptp_container(PTP_CONTAINER_DATA, opcode, tx_id, payload=blob))
            self._enqueue_bulk_in(pack_ptp_container(PTP_CONTAINER_RESPONSE, PTP_RC_OK, tx_id))
        elif opcode in (OC_SDIO_SET_EXT_DEVICE_PROP_VALUE, 0x9207):
            self._pending_write = (opcode, tx_id, params)
            self._pending_write_buf.clear()
        else:
            if self.force_access_denied_once:
                self.force_access_denied_once = False
                self._enqueue_bulk_in(
                    pack_ptp_container(PTP_CONTAINER_RESPONSE, PTP_RC_ACCESS_DENIED, tx_id)
                )
            else:
                rc, payload, rparams = self.mock.read_command(opcode, params)
                if payload:
                    self._enqueue_bulk_in(
                        pack_ptp_container(PTP_CONTAINER_DATA, opcode, tx_id, payload=payload)
                    )
                self._enqueue_bulk_in(
                    pack_ptp_container(PTP_CONTAINER_RESPONSE, rc, tx_id, params=rparams)
                )
        return len(data)

    def _handle_in(self, op: str, size: int, _timeout: int) -> bytes:
        assert op == "read"
        if not self._in_queue:
            raise _FakeTimeoutError("timed out")
        # Coalesce multiple full max_pkt chunks up to `size` until a short packet/ZLP
        out = bytearray()
        while self._in_queue and len(out) < size:
            pkt = self._in_queue.pop(0)
            if not pkt:
                if not out:
                    return b""
                break
            out.extend(pkt)
            if len(pkt) < self.max_pkt:
                break
        return bytes(out)

    def _handle_int(self, op: str, _size: int, timeout: int) -> bytes:
        assert op == "read"
        try:
            item = self._int_queue.get(timeout=max(0.01, timeout / 1000.0))
        except queue.Empty as exc:
            raise _FakeTimeoutError("timed out") from exc
        if isinstance(item, Exception):
            raise item
        return item


def test_parse_ptp_device_info():
    blob = _build_device_info_blob()
    info = parse_ptp_device_info(blob)
    assert info.standard_version == 100
    assert info.manufacturer == "Sony Corporation"
    assert info.model == "ILCE-7M3"
    assert info.device_version == "ILCE-7M3 v4.01"
    assert info.serial_number == "0000000000000000MOCK7M3"
    assert {0x9201, 0x9202, 0x9205, 0x9207, 0x9209}.issubset(set(info.operations_supported))


def test_decode_ptp_event_container():
    pkt_prop = pack_ptp_container(PTP_CONTAINER_EVENT, EC_SONY_PROPERTY_CHANGED, 0, params=[0xD210])
    ev_prop = decode_ptp_event_container(pkt_prop)
    assert ev_prop.kind == "property_changed"
    assert ev_prop.event_code == EC_SONY_PROPERTY_CHANGED
    assert ev_prop.params == [0xD210]
    assert ev_prop.source == "usb"

    pkt_add = pack_ptp_container(PTP_CONTAINER_EVENT, EC_SONY_OBJECT_ADDED, 0, params=[0xFFFFC001])
    ev_add = decode_ptp_event_container(pkt_add)
    assert ev_add.kind == "object_added"
    assert ev_add.params == [0xFFFFC001]

    pkt_rem = pack_ptp_container(PTP_CONTAINER_EVENT, EC_SONY_OBJECT_REMOVED, 0)
    assert decode_ptp_event_container(pkt_rem).kind == "object_removed"


def test_usb_transport_end_to_end_with_lupine_camera(mock_transport: MockPTPTransport):
    fake_dev = _FakeUSBDevice(mock_transport, stale_session=True)
    transport = USBPTPTransport(usb_device=fake_dev)

    with LupineCamera(transport=transport) as cam:
        assert cam.is_connected
        assert cam.protocol_version == 0x00C8
        meta = cam.transport.get_device_metadata()
        assert meta["model"] == "ILCE-7M3"
        assert meta["serial_number"] == "0000000000000000MOCK7M3"
        assert {0x9201, 0x9202, 0x9205, 0x9207, 0x9209}.issubset(
            set(cam.transport.get_supported_vendor_opcodes())
        )

        # Property read & write
        cam.set_dro("off")
        assert cam.get_property("dro_hdr", refresh=True).formatted == "Off"

        # Immediate Response without Data container (e.g. AccessDenied on LiveView)
        fake_dev.force_access_denied_once = True
        frame = cam.get_liveview_frame(retries=3, retry_delay=0.01)
        assert frame.jpeg.startswith(b"\xff\xd8")

        # Async USB Interrupt-IN push events
        received: list[CameraEvent] = []
        unsub = cam.on("*", received.append)
        try:
            with cam.monitor_events(mode="usb", poll_interval=0.05):
                fake_dev.push_interrupt_event(EC_SONY_PROPERTY_CHANGED, [0xD210])
                fake_dev.push_interrupt_event(EC_SONY_OBJECT_ADDED, [0xFFFFC001])
                deadline = time.monotonic() + 1.0
                while len(received) < 2 and time.monotonic() < deadline:
                    time.sleep(0.02)
            assert [e.kind for e in received[:2]] == ["property_changed", "object_added"]
        finally:
            unsub()

        # Disconnect via Interrupt-IN ENODEV
        disc_events: list[CameraEvent] = []
        cam.on("disconnected", disc_events.append)
        with cam.monitor_events(mode="usb", poll_interval=0.05):
            fake_dev.push_interrupt_disconnect()
            deadline = time.monotonic() + 1.0
            while not disc_events and time.monotonic() < deadline:
                time.sleep(0.02)
        assert len(disc_events) == 1


def test_usb_transport_zlp_on_exact_max_packet_write(mock_transport: MockPTPTransport):
    fake_dev = _FakeUSBDevice(mock_transport, max_pkt=16)
    transport = USBPTPTransport(usb_device=fake_dev)
    transport.open()
    try:
        fake_dev.out_packets.clear()
        # 12-byte header + 4-byte payload = 16 bytes (exact multiple of max_pkt=16) -> must emit ZLP
        rc, _ = transport.write_command(OC_SDIO_SET_EXT_DEVICE_PROP_VALUE, b"\x00\x00\x00\x00", [0x5004])
        # (Value may be rejected by mock validation, we're verifying ZLP framing on Bulk OUT)
        assert rc in (PTP_RC_OK, 0x201C)
        assert b"" in fake_dev.out_packets
    finally:
        transport.close()


def test_usb_transport_macos_error_hints_and_libusb_fallback(
    monkeypatch: pytest.MonkeyPatch, mock_transport: MockPTPTransport
):
    from lupine.transport import usb as usb_mod

    fake_dev = _FakeUSBDevice(mock_transport)
    transport = USBPTPTransport(usb_device=fake_dev)

    class _BusyErr(Exception):
        errno = errno.EACCES

    monkeypatch.setattr(usb_mod.sys, "platform", "darwin")
    err_mac = transport._translate_usb_error(_BusyErr("Access denied"))
    assert "ptpcamerad" in str(err_mac)

    monkeypatch.setattr(usb_mod.sys, "platform", "linux")
    err_linux = transport._translate_usb_error(_BusyErr("Access denied"))
    assert "udev" in str(err_linux)

    # Verify macOS Homebrew libusb dylib fallback path helper
    monkeypatch.setattr(
        usb_mod.os.path,
        "exists",
        lambda p: p == "/opt/homebrew/lib/libusb-1.0.dylib",
    )
    assert usb_mod._find_macos_libusb_path() == "/opt/homebrew/lib/libusb-1.0.dylib"
