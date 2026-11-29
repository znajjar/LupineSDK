"""Cross-platform USB Still Image Class (PTP/MTP) transport over libusb/pyusb.

Enables direct USB control of Sony Alpha cameras on Linux (including WSL2 via
usbipd-win) and macOS without gPhoto2 or proprietary SDKs, using standard ISO 15740
PTP USB bulk/interrupt container framing.
"""

from __future__ import annotations

import errno
import os
import struct
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..exceptions import DeviceNotFoundError, DisconnectedError, PTPError, TransportError
from ..protocol.opcodes import (
    EC_SONY_OBJECT_ADDED,
    EC_SONY_OBJECT_REMOVED,
    EC_SONY_PROPERTY_CHANGED,
    PTP_RC_OK,
    format_ptp_rc,
)
from .base import CameraEvent, DeviceInfo, EventCallback, PTPTransport

# USB Still Image Capture Class (PTP / MTP)
USB_CLASS_STILL_IMAGE = 0x06
USB_SUBCLASS_STILL_IMAGE = 0x01
USB_PROTOCOL_PTP = 0x01

SONY_VID = 0x054C

# ISO 15740 PTP USB container types
PTP_CONTAINER_COMMAND = 0x0001
PTP_CONTAINER_DATA = 0x0002
PTP_CONTAINER_RESPONSE = 0x0003
PTP_CONTAINER_EVENT = 0x0004
PTP_HEADER_SIZE = 12

# Standard PTP session & device info opcodes
OC_GET_DEVICE_INFO = 0x1001
OC_OPEN_SESSION = 0x1002
OC_CLOSE_SESSION = 0x1003

# Standard PTP response codes handled by the transport
PTP_RC_SESSION_NOT_OPEN = 0x2003
PTP_RC_SESSION_ALREADY_OPEN = 0x201E

# Standard PTP event codes
EC_PTP_OBJECT_ADDED = 0x4002
EC_PTP_OBJECT_REMOVED = 0x4003
EC_PTP_DEVICE_PROP_CHANGED = 0x4006

# Bulk read chunk cap (multiple of 512 / 1024 for fast ARW/JPEG transfers)
_BULK_CHUNK_SIZE = 262144

# Errno values indicating USB disconnect / device gone
_DISCONNECT_ERRNOS = frozenset(
    {
        errno.ENODEV,
        errno.ENOENT,
        getattr(errno, "ESHUTDOWN", 108),
        getattr(errno, "EPROTO", 71),
    }
)


@dataclass
class PTPDeviceInfo:
    """Decoded standard PTP GetDeviceInfo (0x1001) dataset."""

    standard_version: int = 0
    vendor_extension_id: int = 0
    vendor_extension_version: int = 0
    vendor_extension_desc: str = ""
    functional_mode: int = 0
    operations_supported: list[int] = field(default_factory=list)
    events_supported: list[int] = field(default_factory=list)
    device_properties_supported: list[int] = field(default_factory=list)
    capture_formats: list[int] = field(default_factory=list)
    image_formats: list[int] = field(default_factory=list)
    manufacturer: str = ""
    model: str = ""
    device_version: str = ""
    serial_number: str = ""


def _read_ptp_string(buf: bytes, offset: int) -> tuple[str, int]:
    if offset >= len(buf):
        return "", offset
    count = buf[offset]
    offset += 1
    if count == 0:
        return "", offset
    end = offset + count * 2
    raw = buf[offset:end]
    return raw.decode("utf-16le", errors="replace").rstrip("\x00"), end


def _read_ptp_u16_array(buf: bytes, offset: int) -> tuple[list[int], int]:
    if offset + 4 > len(buf):
        return [], offset
    count = struct.unpack_from("<I", buf, offset)[0]
    offset += 4
    byte_len = count * 2
    if offset + byte_len > len(buf):
        count = max(0, (len(buf) - offset) // 2)
    vals = list(struct.unpack_from(f"<{count}H", buf, offset)) if count else []
    return vals, offset + count * 2


def parse_ptp_device_info(data: bytes) -> PTPDeviceInfo:
    """Parse an ISO 15740 PTP DeviceInfo (0x1001) binary payload."""
    if len(data) < 8:
        raise PTPError(f"PTP DeviceInfo payload too short ({len(data)} bytes)")
    std_ver, vendor_ext_id, vendor_ext_ver = struct.unpack_from("<HIH", data, 0)
    offset = 8
    vendor_ext_desc, offset = _read_ptp_string(data, offset)
    functional_mode = struct.unpack_from("<H", data, offset)[0] if offset + 2 <= len(data) else 0
    offset += 2
    ops, offset = _read_ptp_u16_array(data, offset)
    events, offset = _read_ptp_u16_array(data, offset)
    props, offset = _read_ptp_u16_array(data, offset)
    capture_fmts, offset = _read_ptp_u16_array(data, offset)
    image_fmts, offset = _read_ptp_u16_array(data, offset)
    manufacturer, offset = _read_ptp_string(data, offset)
    model, offset = _read_ptp_string(data, offset)
    device_version, offset = _read_ptp_string(data, offset)
    serial_number, offset = _read_ptp_string(data, offset)
    return PTPDeviceInfo(
        standard_version=std_ver,
        vendor_extension_id=vendor_ext_id,
        vendor_extension_version=vendor_ext_ver,
        vendor_extension_desc=vendor_ext_desc,
        functional_mode=functional_mode,
        operations_supported=ops,
        events_supported=events,
        device_properties_supported=props,
        capture_formats=capture_fmts,
        image_formats=image_fmts,
        manufacturer=manufacturer,
        model=model,
        device_version=device_version,
        serial_number=serial_number,
    )


def pack_ptp_container(
    container_type: int,
    code: int,
    transaction_id: int,
    params: Sequence[int] = (),
    payload: bytes = b"",
) -> bytes:
    """Pack a PTP USB bulk container (Command, Data, Response, or Event)."""
    if params and payload:
        raise ValueError("PTP container cannot carry both params and raw payload")
    body = (
        struct.pack(f"<{len(params)}I", *(int(p) & 0xFFFFFFFF for p in params))
        if params
        else payload
    )
    total_len = PTP_HEADER_SIZE + len(body)
    return struct.pack("<IHHI", total_len, container_type, code, transaction_id) + body


def unpack_ptp_header(data: bytes) -> tuple[int, int, int, int]:
    """Unpack a 12-byte PTP USB container header -> (length, type, code, tx_id)."""
    if len(data) < PTP_HEADER_SIZE:
        raise TransportError(f"Short PTP USB container header ({len(data)} bytes)")
    return struct.unpack_from("<IHHI", data, 0)


def _unpack_u32_params(payload: bytes) -> list[int]:
    count = len(payload) // 4
    if count == 0:
        return []
    return list(struct.unpack_from(f"<{count}I", payload, 0))


def decode_ptp_event_container(
    data: bytes,
    timestamp: float | None = None,
    source: str = "usb",
) -> CameraEvent:
    """Decode a raw USB Interrupt-IN PTP Event container into a CameraEvent."""
    ts = time.time() if timestamp is None else timestamp
    length, ctype, event_code, _tx_id = unpack_ptp_header(data)
    if ctype != PTP_CONTAINER_EVENT:
        raise TransportError(f"Expected PTP Event container (4), got type {ctype}")
    body_end = min(len(data), max(PTP_HEADER_SIZE, length))
    params = _unpack_u32_params(data[PTP_HEADER_SIZE:body_end])

    if event_code in (EC_SONY_OBJECT_ADDED, EC_PTP_OBJECT_ADDED):
        kind = "object_added"
    elif event_code in (EC_SONY_OBJECT_REMOVED, EC_PTP_OBJECT_REMOVED):
        kind = "object_removed"
    elif event_code in (EC_SONY_PROPERTY_CHANGED, EC_PTP_DEVICE_PROP_CHANGED):
        kind = "property_changed"
    elif event_code >= 0xC000:
        kind = "vendor_event"
    else:
        kind = "unknown"

    return CameraEvent(
        kind=kind,
        event_code=event_code,
        params=params,
        timestamp=ts,
        source=source,
    )


_MACOS_LIBUSB_CANDIDATES = (
    "/opt/homebrew/lib/libusb-1.0.dylib",
    "/usr/local/lib/libusb-1.0.dylib",
    "/opt/local/lib/libusb-1.0.dylib",
)


def _find_macos_libusb_path() -> str | None:
    """Return the first existing Homebrew/MacPorts libusb-1.0 dylib path on macOS."""
    for path in _MACOS_LIBUSB_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def _import_pyusb():
    """Lazily import pyusb and locate a working libusb-1.0 backend."""
    try:
        import usb.backend.libusb1 as libusb1  # type: ignore
        import usb.core  # type: ignore
        import usb.util  # type: ignore
    except ImportError as exc:
        raise TransportError(
            "pyusb is required for Linux/macOS USB transport. "
            "Install it with: pip install pyusb"
        ) from exc

    backend = libusb1.get_backend()
    if backend is None and sys.platform == "darwin":
        # Non-Homebrew Pythons on Apple Silicon often omit /opt/homebrew/lib from find_library
        dylib = _find_macos_libusb_path()
        if dylib is not None:
            backend = libusb1.get_backend(find_library=lambda _name: dylib)

    if backend is None:
        # Optional fallback if libusb-package wheel is installed
        try:
            import libusb_package  # type: ignore

            backend = libusb_package.get_libusb1_backend()
        except ImportError:
            backend = None

    if backend is None:
        if sys.platform == "darwin":
            hint = "On macOS install it with: brew install libusb"
        else:
            hint = "On Debian/Ubuntu install it with: sudo apt install libusb-1.0-0"
        raise TransportError(f"No libusb-1.0 shared library found. {hint}")
    return usb.core, usb.util, backend


def _find_ptp_interface(dev: Any) -> Any | None:
    """Return the USB Still Image Class (PTP) interface descriptor, if present."""
    try:
        cfg = dev.get_active_configuration()
    except Exception:
        try:
            cfg = dev[0]
        except Exception:
            return None

    for intf in cfg:
        if (
            intf.bInterfaceClass == USB_CLASS_STILL_IMAGE
            and intf.bInterfaceSubClass == USB_SUBCLASS_STILL_IMAGE
            and intf.bInterfaceProtocol == USB_PROTOCOL_PTP
        ):
            return intf
    return None


def _safe_usb_string(usb_util: Any, dev: Any, index: int | None) -> str:
    if not index:
        return ""
    try:
        val = usb_util.get_string(dev, index)
        return str(val).strip() if val else ""
    except Exception:
        return ""


def _format_usb_device_id(dev: Any) -> str:
    bus = getattr(dev, "bus", 0) or 0
    addr = getattr(dev, "address", 0) or 0
    return f"usb:{dev.idVendor:04x}:{dev.idProduct:04x}:bus{bus:03d}:addr{addr:03d}"


def _parse_vid_pid(val: str | int | None) -> int | None:
    if val is None:
        return None
    if isinstance(val, int):
        return val
    s = val.strip().lower()
    if s.startswith("0x"):
        return int(s, 16)
    return int(s, 16)


def _device_to_info(usb_util: Any, dev: Any) -> DeviceInfo:
    manufacturer = _safe_usb_string(usb_util, dev, getattr(dev, "iManufacturer", 0))
    product = _safe_usb_string(usb_util, dev, getattr(dev, "iProduct", 0))
    if not product and dev.idVendor == SONY_VID:
        product = f"Sony Camera (0x{dev.idProduct:04X})"
    if not manufacturer and dev.idVendor == SONY_VID:
        manufacturer = "Sony Corporation"
    return DeviceInfo(
        device_id=_format_usb_device_id(dev),
        friendly_name=product or f"USB {dev.idVendor:04x}:{dev.idProduct:04x}",
        manufacturer=manufacturer,
        description=product,
    )


def list_usb_devices(only_still_image: bool = True) -> list[DeviceInfo]:
    """Enumerate connected USB Still Image (PTP) devices via libusb."""
    usb_core, usb_util, backend = _import_pyusb()
    devices: list[DeviceInfo] = []
    for dev in usb_core.find(find_all=True, backend=backend) or ():
        if only_still_image and _find_ptp_interface(dev) is None:
            continue
        devices.append(_device_to_info(usb_util, dev))
    return devices


def find_sony_usb_cameras(
    vid: str | int = "054c",
    pid: str | int | None = None,
    name_contains: str | None = None,
) -> list[DeviceInfo]:
    """Return all connected Sony USB Still Image (PTP) cameras matching filters."""
    usb_core, usb_util, backend = _import_pyusb()
    vid_int = _parse_vid_pid(vid)
    pid_int = _parse_vid_pid(pid)

    find_kwargs: dict[str, Any] = {"find_all": True, "backend": backend}
    if vid_int is not None:
        find_kwargs["idVendor"] = vid_int
    if pid_int is not None:
        find_kwargs["idProduct"] = pid_int

    matches: list[DeviceInfo] = []
    for dev in usb_core.find(**find_kwargs) or ():
        if _find_ptp_interface(dev) is None:
            continue
        info = _device_to_info(usb_util, dev)
        if name_contains and name_contains.lower() not in info.friendly_name.lower():
            continue
        matches.append(info)
    return matches


def find_sony_usb_camera(
    vid: str | int = "054c",
    pid: str | int | None = None,
    name_contains: str | None = None,
) -> DeviceInfo | None:
    """Find the first connected Sony USB Still Image (PTP) camera."""
    matches = find_sony_usb_cameras(vid=vid, pid=pid, name_contains=name_contains)
    return matches[0] if matches else None


class USBPTPTransport(PTPTransport):
    """Direct libusb/pyusb ISO 15740 PTP transport with Interrupt-IN async events."""

    def __init__(
        self,
        device_id: str | None = None,
        vid: int = SONY_VID,
        pid: int | None = None,
        timeout_ms: int = 10000,
        usb_device: Any = None,
    ) -> None:
        self._lock = threading.RLock()
        self._vid = vid
        self._pid = pid
        self._timeout_ms = timeout_ms
        self._injected_device = usb_device

        self._dev: Any = None
        self._usb_core: Any = None
        self._usb_util: Any = None
        self._intf_num: int | None = None
        self._detached_kernel_driver = False
        self._ep_out: Any = None
        self._ep_in: Any = None
        self._ep_int: Any = None
        self._max_pkt_out: int = 512
        self._max_pkt_in: int = 512

        self._session_id: int = 1
        self._tx_id: int = 0
        self._open = False
        self._ptp_info: PTPDeviceInfo = PTPDeviceInfo()

        self._event_lock = threading.RLock()
        self._subscribers: dict[int, EventCallback] = {}
        self._next_token = 1
        self._event_stop = threading.Event()
        self._event_thread: threading.Thread | None = None

        if usb_device is not None:
            self.device_id = device_id or _format_usb_device_id(usb_device)
            self.device_info = DeviceInfo(
                device_id=self.device_id,
                friendly_name="ILCE-7M3",
                manufacturer="Sony Corporation",
                description="ILCE-7M3",
            )
        elif device_id is None:
            info = find_sony_usb_camera(vid=vid, pid=pid)
            if info is None:
                raise DeviceNotFoundError(
                    "No Sony USB PTP camera found. Ensure the camera is powered on, "
                    "USB Connection is set to PC Remote, and (under WSL) attached via usbipd."
                )
            self.device_info = info
            self.device_id = info.device_id
        else:
            self.device_id = device_id
            self.device_info = DeviceInfo(device_id, "", "", "")

    @property
    def is_open(self) -> bool:
        return self._open and self._dev is not None

    def _translate_usb_error(self, exc: Exception) -> TransportError:
        err_no = getattr(exc, "errno", None)
        msg = str(exc)
        if err_no in _DISCONNECT_ERRNOS or "No such device" in msg:
            return DisconnectedError(f"USB camera disconnected: {exc}")
        if err_no in (errno.EACCES, errno.EBUSY) or "Access denied" in msg or "Resource busy" in msg:
            if sys.platform == "darwin":
                return TransportError(
                    f"Unable to claim USB camera ({self.device_id}): {exc}. "
                    "Close Photos/Image Capture or run 'killall ptpcamerad' before connecting."
                )
            return TransportError(
                f"Permission denied opening USB camera ({self.device_id}): {exc}. "
                "Add a udev rule for Sony cameras: "
                'echo \'SUBSYSTEM=="usb", ATTR{idVendor}=="054c", MODE="0666"\' | '
                "sudo tee /etc/udev/rules.d/99-lupine-sony.rules && "
                "sudo udevadm control --reload-rules && sudo udevadm trigger"
            )
        if err_no == errno.ETIMEDOUT or "timed out" in msg.lower():
            return TransportError(
                f"USB PTP timeout ({self.device_id}): {exc}. "
                "Ensure the camera is awake in PC Remote mode (under WSL2/usbipd-win, "
                "use 'usbipd bind --force --busid <BUSID>' so Windows WPD does not hold the camera)."
            )
        return TransportError(f"USB PTP error: {exc}")

    def _locate_usb_device(self) -> Any:
        if self._injected_device is not None:
            return self._injected_device

        usb_core, usb_util, backend = _import_pyusb()
        self._usb_core = usb_core
        self._usb_util = usb_util

        # Match exact device_id if provided (usb:vvvv:pppp:busBBB:addrAAA)
        target_vid = self._vid
        target_pid = self._pid
        target_bus: int | None = None
        target_addr: int | None = None
        if self.device_id.startswith("usb:"):
            parts = self.device_id.split(":")
            if len(parts) >= 3:
                try:
                    target_vid = int(parts[1], 16)
                    target_pid = int(parts[2], 16)
                except ValueError:
                    pass
            for part in parts[3:]:
                if part.startswith("bus"):
                    try:
                        target_bus = int(part[3:])
                    except ValueError:
                        pass
                elif part.startswith("addr"):
                    try:
                        target_addr = int(part[4:])
                    except ValueError:
                        pass

        kwargs: dict[str, Any] = {"find_all": True, "backend": backend}
        if target_vid is not None:
            kwargs["idVendor"] = target_vid
        if target_pid is not None:
            kwargs["idProduct"] = target_pid

        candidates = list(usb_core.find(**kwargs) or ())
        for dev in candidates:
            if _find_ptp_interface(dev) is None:
                continue
            if target_bus is not None and getattr(dev, "bus", None) != target_bus:
                continue
            if target_addr is not None and getattr(dev, "address", None) != target_addr:
                continue
            return dev

        # Fallback: match VID/PID even if bus/addr changed after reconnect
        for dev in candidates:
            if _find_ptp_interface(dev) is not None:
                return dev

        raise DeviceNotFoundError(f"USB camera {self.device_id} not found.")

    def _discover_endpoints(self, intf: Any) -> tuple[Any, Any, Any]:
        ep_out = None
        ep_in = None
        ep_int = None
        for ep in intf:
            bm_attr = ep.bmAttributes & 0x03
            is_in = bool(ep.bEndpointAddress & 0x80)
            if bm_attr == 0x02:  # Bulk
                if is_in:
                    ep_in = ep
                else:
                    ep_out = ep
            elif bm_attr == 0x03 and is_in:  # Interrupt IN
                ep_int = ep
        if ep_out is None or ep_in is None:
            raise TransportError("PTP interface is missing Bulk IN or Bulk OUT endpoints.")
        return ep_out, ep_in, ep_int

    def open(self) -> None:
        with self._lock:
            if self._open:
                return

            dev = self._locate_usb_device()
            intf = _find_ptp_interface(dev)
            if intf is None:
                raise TransportError(
                    "Selected USB device does not expose a Still Image (PTP) interface."
                )

            try:
                if self._usb_util is not None:
                    try:
                        if dev.is_kernel_driver_active(intf.bInterfaceNumber):
                            dev.detach_kernel_driver(intf.bInterfaceNumber)
                            self._detached_kernel_driver = True
                    except (NotImplementedError, AttributeError):
                        pass
                    except Exception as kexc:
                        kmsg = str(kexc).lower()
                        kerrno = getattr(kexc, "errno", None)
                        if not (
                            "not supported" in kmsg
                            or "not implemented" in kmsg
                            or kerrno in (getattr(errno, "ENOTSUP", 45), getattr(errno, "EOPNOTSUPP", 102))
                        ):
                            raise
                    self._usb_util.claim_interface(dev, intf.bInterfaceNumber)

                ep_out, ep_in, ep_int = self._discover_endpoints(intf)
                self._dev = dev
                self._intf_num = intf.bInterfaceNumber
                self._ep_out = ep_out
                self._ep_in = ep_in
                self._ep_int = ep_int
                self._max_pkt_out = max(1, int(getattr(ep_out, "wMaxPacketSize", 512) or 512))
                self._max_pkt_in = max(1, int(getattr(ep_in, "wMaxPacketSize", 512) or 512))
                self._tx_id = 0
                self._open = True

                # Open PTP session (tx_id = 0 per ISO 15740)
                rc, _ = self._execute_no_data(OC_OPEN_SESSION, [self._session_id], tx_id=0)
                if rc == PTP_RC_SESSION_ALREADY_OPEN:
                    # Recover stale session left by an unclean previous exit
                    self._execute_no_data(OC_CLOSE_SESSION, [], tx_id=self._next_tx_id())
                    self._tx_id = 0
                    rc, _ = self._execute_no_data(OC_OPEN_SESSION, [self._session_id], tx_id=0)
                if rc != PTP_RC_OK:
                    raise PTPError(
                        f"PTP OpenSession failed with {format_ptp_rc(rc)}", response_code=rc
                    )

                # Read standard PTP DeviceInfo (populates metadata & supported vendor opcodes)
                rc_info, raw_info, _ = self.read_command(OC_GET_DEVICE_INFO, [])
                if rc_info != PTP_RC_OK:
                    raise PTPError(
                        f"PTP GetDeviceInfo failed with {format_ptp_rc(rc_info)}",
                        response_code=rc_info,
                    )
                self._ptp_info = parse_ptp_device_info(raw_info)
                self.device_id = _format_usb_device_id(dev)
                self.device_info = DeviceInfo(
                    device_id=self.device_id,
                    friendly_name=self._ptp_info.model or self.device_info.friendly_name,
                    manufacturer=self._ptp_info.manufacturer or self.device_info.manufacturer,
                    description=self._ptp_info.model or self.device_info.description,
                )
            except Exception as exc:
                self._cleanup_usb()
                if isinstance(exc, (TransportError, PTPError, DeviceNotFoundError)):
                    raise
                raise self._translate_usb_error(exc) from exc

    def _cleanup_usb(self) -> None:
        self._stop_event_thread()
        dev = self._dev
        intf_num = self._intf_num
        self._open = False
        self._dev = None
        self._ep_out = None
        self._ep_in = None
        self._ep_int = None
        self._intf_num = None

        if dev is not None and self._usb_util is not None:
            if intf_num is not None:
                try:
                    self._usb_util.release_interface(dev, intf_num)
                except Exception:
                    pass
                if self._detached_kernel_driver:
                    try:
                        dev.attach_kernel_driver(intf_num)
                    except Exception:
                        pass
                    self._detached_kernel_driver = False
            try:
                self._usb_util.dispose_resources(dev)
            except Exception:
                pass

    def close(self) -> None:
        self._stop_event_thread()
        with self._lock:
            if self._open and self._dev is not None:
                try:
                    self._execute_no_data(OC_CLOSE_SESSION, [], tx_id=self._next_tx_id())
                except Exception:
                    pass
            with self._event_lock:
                self._subscribers.clear()
            self._cleanup_usb()

    def _require_open(self) -> None:
        if not self._open or self._dev is None:
            raise TransportError("USB transport is not open. Call open() first.")

    def _next_tx_id(self) -> int:
        self._tx_id += 1
        if self._tx_id >= 0xFFFFFFFF:
            self._tx_id = 1
        return self._tx_id

    def _write_bulk(self, data: bytes) -> None:
        try:
            offset = 0
            total = len(data)
            while offset < total:
                chunk = data[offset : offset + _BULK_CHUNK_SIZE]
                written = self._ep_out.write(chunk, timeout=self._timeout_ms)
                if written <= 0:
                    raise TransportError("USB bulk OUT wrote 0 bytes")
                offset += int(written)
            # ISO 15740: send ZLP when transfer ends on an exact wMaxPacketSize boundary
            if total > 0 and (total % self._max_pkt_out) == 0:
                self._ep_out.write(b"", timeout=self._timeout_ms)
        except Exception as exc:
            if isinstance(exc, TransportError):
                raise
            if getattr(exc, "errno", None) == errno.EPIPE and self._dev is not None:
                try:
                    self._dev.clear_halt(self._ep_out.bEndpointAddress)
                except Exception:
                    pass
            raise self._translate_usb_error(exc) from exc

    def _read_bulk(self, size: int) -> bytes:
        try:
            raw = self._ep_in.read(size, timeout=self._timeout_ms)
            return bytes(raw)
        except Exception as exc:
            if getattr(exc, "errno", None) == errno.EPIPE and self._dev is not None:
                try:
                    self._dev.clear_halt(self._ep_in.bEndpointAddress)
                except Exception:
                    pass
            raise self._translate_usb_error(exc) from exc

    def _read_container(
        self, initial: bytes = b""
    ) -> tuple[int, int, int, bytes, bytes]:
        """Read one complete PTP container from Bulk IN.

        Returns `(container_type, code, tx_id, payload, leftover_bytes)`.
        Skips any leading 0-byte ZLP packets cleanly.
        """
        buf = bytearray(initial)
        # Read first non-empty packet sized to max_pkt_in so a short Data container
        # never accidentally merges with the subsequent Response container.
        while len(buf) < PTP_HEADER_SIZE:
            chunk = self._read_bulk(self._max_pkt_in)
            if not chunk:
                if buf:
                    raise TransportError("Unexpected ZLP inside PTP container header.")
                # Skip trailing ZLP from a previous exact-multiple-of-max_pkt transfer
                continue
            buf.extend(chunk)

        total_len, ctype, code, tx_id = unpack_ptp_header(bytes(buf[:PTP_HEADER_SIZE]))

        if total_len == 0xFFFFFFFF:
            # Unbounded transfer: read until a short packet or ZLP terminates the transfer
            last_len = len(buf)
            while last_len > 0 and (last_len % self._max_pkt_in) == 0:
                chunk = self._read_bulk(_BULK_CHUNK_SIZE)
                last_len = len(chunk)
                if last_len == 0:
                    break
                buf.extend(chunk)
                if last_len < _BULK_CHUNK_SIZE:
                    break
            return ctype, code, tx_id, bytes(buf[PTP_HEADER_SIZE:]), b""

        if total_len < PTP_HEADER_SIZE:
            raise TransportError(f"Invalid PTP container length: {total_len}")

        while len(buf) < total_len:
            remaining = total_len - len(buf)
            # Round read request up to a multiple of wMaxPacketSize to prevent EOVERFLOW
            req = ((remaining + self._max_pkt_in - 1) // self._max_pkt_in) * self._max_pkt_in
            req = min(_BULK_CHUNK_SIZE, req)
            chunk = self._read_bulk(req)
            if not chunk:
                break
            buf.extend(chunk)

        if len(buf) < total_len:
            raise TransportError(
                f"Truncated PTP container: expected {total_len} bytes, got {len(buf)}"
            )

        payload = bytes(buf[PTP_HEADER_SIZE:total_len])
        leftover = bytes(buf[total_len:])
        return ctype, code, tx_id, payload, leftover

    def _read_response(self, initial: bytes = b"") -> tuple[int, list[int]]:
        ctype, rc, _tx_id, payload, _leftover = self._read_container(initial=initial)
        if ctype != PTP_CONTAINER_RESPONSE:
            raise TransportError(
                f"Expected PTP Response container (3), got type {ctype} (code=0x{rc:04X})"
            )
        return rc, _unpack_u32_params(payload)

    def _execute_no_data(
        self, opcode: int, op_params: Sequence[int], tx_id: int
    ) -> tuple[int, list[int]]:
        cmd = pack_ptp_container(PTP_CONTAINER_COMMAND, opcode, tx_id, params=op_params)
        self._write_bulk(cmd)
        return self._read_response()

    def send_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command with no data phase."""
        with self._lock:
            self._require_open()
            return self._execute_no_data(opcode, op_params, tx_id=self._next_tx_id())

    def read_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, bytes, list[int]]:
        """Execute a PTP command with an inbound (device -> host) data phase."""
        with self._lock:
            self._require_open()
            tx_id = self._next_tx_id()
            cmd = pack_ptp_container(PTP_CONTAINER_COMMAND, opcode, tx_id, params=op_params)
            self._write_bulk(cmd)

            ctype, code, _rx_tx, payload, leftover = self._read_container()
            if ctype == PTP_CONTAINER_RESPONSE:
                # Camera rejected command immediately without sending a Data container
                return code, b"", _unpack_u32_params(payload)
            if ctype != PTP_CONTAINER_DATA:
                raise TransportError(
                    f"Expected PTP Data (2) or Response (3) container, got type {ctype}"
                )

            rc, resp_params = self._read_response(initial=leftover)
            return rc, payload, resp_params

    def write_command(
        self, opcode: int, data: bytes, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command with an outbound (host -> device) data phase."""
        with self._lock:
            self._require_open()
            tx_id = self._next_tx_id()
            cmd = pack_ptp_container(PTP_CONTAINER_COMMAND, opcode, tx_id, params=op_params)
            self._write_bulk(cmd)
            data_pkt = pack_ptp_container(
                PTP_CONTAINER_DATA, opcode, tx_id, payload=bytes(data)
            )
            self._write_bulk(data_pkt)
            return self._read_response()

    def get_supported_vendor_opcodes(self) -> list[int]:
        """Return vendor-extended PTP opcodes (>= 0x9000) reported by GetDeviceInfo."""
        with self._lock:
            self._require_open()
            return [op for op in self._ptp_info.operations_supported if op >= 0x9000]

    def get_device_metadata(self) -> dict[str, str]:
        """Return standard PTP device metadata (model, firmware, serial, protocol)."""
        with self._lock:
            self._require_open()
            info = self._ptp_info
            meta: dict[str, str] = {"device_id": self.device_id}
            if info.model:
                meta["friendly_name"] = info.model
                meta["model"] = info.model
            if info.manufacturer:
                meta["manufacturer"] = info.manufacturer
            if info.serial_number:
                meta["serial_number"] = info.serial_number
            if info.device_version:
                meta["firmware_version"] = info.device_version
            if info.vendor_extension_desc:
                meta["protocol"] = info.vendor_extension_desc
            return meta

    # --- Native USB Interrupt-IN Push Events ---

    def _start_event_thread(self) -> None:
        if self._ep_int is None:
            return
        if self._event_thread is not None and self._event_thread.is_alive():
            return
        self._event_stop.clear()
        self._event_thread = threading.Thread(
            target=self._event_reader_loop,
            name="LupineUSBInterruptEvents",
            daemon=True,
        )
        self._event_thread.start()

    def _stop_event_thread(self, timeout: float = 1.5) -> None:
        self._event_stop.set()
        t = self._event_thread
        self._event_thread = None
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=timeout)

    def _dispatch_event(self, event: CameraEvent) -> None:
        with self._event_lock:
            callbacks = list(self._subscribers.values())
        for cb in callbacks:
            try:
                cb(event)
            except Exception:
                pass

    def _event_reader_loop(self) -> None:
        ep_int = self._ep_int
        if ep_int is None:
            return
        read_size = max(64, int(getattr(ep_int, "wMaxPacketSize", 64) or 64))
        while not self._event_stop.is_set() and self._open:
            try:
                raw = bytes(ep_int.read(read_size, timeout=200))
            except Exception as exc:
                err_no = getattr(exc, "errno", None)
                name = type(exc).__name__
                if err_no == errno.ETIMEDOUT or "Timeout" in name or "timed out" in str(exc).lower():
                    continue
                if err_no in _DISCONNECT_ERRNOS or "No such device" in str(exc):
                    self._dispatch_event(
                        CameraEvent(
                            kind="disconnected",
                            timestamp=time.time(),
                            source="usb",
                            data={"error": str(exc)},
                        )
                    )
                    break
                # Brief backoff on transient USB error
                self._event_stop.wait(0.05)
                continue

            if len(raw) < PTP_HEADER_SIZE:
                continue
            try:
                ev = decode_ptp_event_container(raw, source="usb")
            except Exception:
                continue
            self._dispatch_event(ev)

    def subscribe_events(self, callback: EventCallback) -> Any:
        """Subscribe to native USB Interrupt-IN PTP push events."""
        with self._lock:
            self._require_open()
            if self._ep_int is None:
                raise NotImplementedError(
                    "USB camera interface does not expose a PTP Interrupt-IN endpoint."
                )
        with self._event_lock:
            token = self._next_token
            self._next_token += 1
            self._subscribers[token] = callback
            self._start_event_thread()
            return token

    def unsubscribe_events(self, token: Any) -> None:
        """Unsubscribe from USB Interrupt-IN PTP push events."""
        stop_needed = False
        with self._event_lock:
            self._subscribers.pop(token, None)
            stop_needed = len(self._subscribers) == 0
        if stop_needed:
            self._stop_event_thread()

    def pump_events(self, timeout: float = 0.05) -> None:
        """Sleep cleanly while the background Interrupt-IN thread delivers events."""
        if timeout > 0:
            time.sleep(timeout)
