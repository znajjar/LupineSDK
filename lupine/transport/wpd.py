"""Native Windows WPD (Windows Portable Devices) PTP/MTP transport with async events.

Uses Windows' built-in PortableDeviceApi / wpdmtp.inf driver via COM (comtypes),
requiring no USB driver replacement (no Zadig / WinUSB swap).
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import POINTER, byref, c_ubyte, c_uint32, c_uint64, c_ulong, c_void_p, c_wchar_p
from typing import Any, Sequence

from ..exceptions import DeviceNotFoundError, DisconnectedError, PTPError, TransportError
from ..protocol.opcodes import (
    EC_SONY_OBJECT_ADDED,
    EC_SONY_OBJECT_REMOVED,
    EC_SONY_PROPERTY_CHANGED,
)
from .base import CameraEvent, DeviceInfo, EventCallback, PTPTransport

# Lazy-loaded Windows COM type libraries so pure-protocol/mock tests can import safely
_com_lock = threading.RLock()
_wpd_api: Any = None
_wpd_types: Any = None
_comtypes: Any = None
_comtypes_client: Any = None
_ole32: Any = None
_KEYS_INITIALIZED = False

# WPD GUIDs
_GUID_COMMON = "{F0422A9C-5DC8-4440-B5BD-5DF28835658A}"
_GUID_CLIENT_INFO = "{204D9F0C-2292-4080-9F42-40664E70F859}"
_GUID_MTP_EXT = "{4D545058-1A2E-4106-A357-771E0819FC56}"
_GUID_MTP_EXT_EVENT = "{4D545058-EF88-4E4D-95C3-4F327F728A96}"
_GUID_DEV_PROPS = "{26D4979A-E643-4626-9E2B-736DC0C92FDC}"
_GUID_EVENT_PARAMS = "{15AB1953-F817-4FEF-A921-5676E838F6E0}"

# WPD Event GUIDs
WPD_EVENT_DEVICE_REMOVED = "{E4CBCA1B-6918-48B9-85EE-02BE7C850AF9}"
WPD_EVENT_OBJECT_ADDED = "{A726DA95-E207-4B02-8D44-BEF2E86CBFC7}"
WPD_EVENT_OBJECT_REMOVED = "{BE82AB88-A52C-4823-96E5-D00165476D91}"
WPD_EVENT_DEVICE_RESET = "{7755CF53-C1ED-44F3-B5A2-4451F4907B6B}"
WPD_EVENT_MTP_VENDOR_BASE_SUFFIX = "-5738-4FF2-8445-BE3126691059"

# MTP Extension command IDs (category = _GUID_MTP_EXT)
CMD_MTP_EXT_GET_SUPPORTED_VENDOR_OPCODES = 11
CMD_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE = 12
CMD_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_READ = 13
CMD_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_WRITE = 14
CMD_MTP_EXT_READ_DATA = 15
CMD_MTP_EXT_WRITE_DATA = 16
CMD_MTP_EXT_END_DATA_TRANSFER = 17

# Access flags
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000

# COM HRESULTs indicating the camera was disconnected or WUDFHost shut down
_DISCONNECTED_HRESULTS = frozenset(
    {
        0x802A0002,  # E_WPD_DEVICE_NOT_OPEN / WUDF shutdown (-2144731134)
        0x80070141,  # ERROR_DEVICE_NOT_CONNECTED / stalled
        0x8007001F,  # ERROR_GEN_FAILURE
        0x8007048F,  # ERROR_DEVICE_NOT_CONNECTED
        0x800700AA,  # ERROR_BUSY
    }
)

# Populated lazily by _ensure_wpd()
WPD_CLIENT_NAME: Any = None
WPD_CLIENT_MAJOR_VERSION: Any = None
WPD_CLIENT_MINOR_VERSION: Any = None
WPD_CLIENT_REVISION: Any = None
WPD_CLIENT_DESIRED_ACCESS: Any = None
WPD_PROPERTY_COMMON_COMMAND_CATEGORY: Any = None
WPD_PROPERTY_COMMON_COMMAND_ID: Any = None
WPD_PROPERTY_COMMON_HRESULT: Any = None
WPD_PROPERTY_MTP_EXT_OPERATION_CODE: Any = None
WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS: Any = None
WPD_PROPERTY_MTP_EXT_RESPONSE_CODE: Any = None
WPD_PROPERTY_MTP_EXT_RESPONSE_PARAMS: Any = None
WPD_PROPERTY_MTP_EXT_VENDOR_OPERATION_CODES: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_WRITTEN: Any = None
WPD_PROPERTY_MTP_EXT_TRANSFER_DATA: Any = None
WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE: Any = None
WPD_PROPERTY_MTP_EXT_EVENT_PARAMS: Any = None
WPD_RESOURCE_DEFAULT: Any = None
WPD_DEVICE_FIRMWARE_VERSION: Any = None
WPD_DEVICE_MANUFACTURER: Any = None
WPD_DEVICE_MODEL: Any = None
WPD_DEVICE_SERIAL_NUMBER: Any = None
WPD_DEVICE_FRIENDLY_NAME: Any = None
WPD_DEVICE_PROTOCOL: Any = None
WPD_EVENT_PARAMETER_EVENT_ID: Any = None


class _PropVariantUI4(ctypes.Structure):
    """Minimal PROPVARIANT layout for VT_UI4 (19) on 64-bit Windows."""

    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("wReserved1", ctypes.c_ushort),
        ("wReserved2", ctypes.c_ushort),
        ("wReserved3", ctypes.c_ushort),
        ("ulVal", c_uint32),
        ("_pad", c_uint32),
        ("_pad2", c_uint64),
    ]


def _ensure_coinit() -> None:
    """Initialize COM on the current thread as MTA, tolerating already-set apartments."""
    global _comtypes
    if _comtypes is None:
        import comtypes  # type: ignore

        _comtypes = comtypes
    try:
        _comtypes.CoInitializeEx(_comtypes.COINIT_MULTITHREADED)
    except OSError as exc:
        # RPC_E_CHANGED_MODE (-2147417850 / 0x80010106) means thread already chose STA
        winerr = getattr(exc, "winerror", None)
        if winerr != -2147417850:
            raise


def _pkey(guid_str: str, pid: int, module: Any = None):
    mod = module if module is not None else _wpd_types
    key = mod._tagpropertykey()
    key.fmtid = _comtypes.GUID(guid_str)
    key.pid = pid
    return key


def _ensure_wpd() -> None:
    """Load PortableDeviceApi.dll / PortableDeviceTypes.dll COM wrappers once."""
    global _wpd_api, _wpd_types, _comtypes, _comtypes_client, _ole32, _KEYS_INITIALIZED
    global WPD_CLIENT_NAME, WPD_CLIENT_MAJOR_VERSION, WPD_CLIENT_MINOR_VERSION
    global WPD_CLIENT_REVISION, WPD_CLIENT_DESIRED_ACCESS
    global WPD_PROPERTY_COMMON_COMMAND_CATEGORY, WPD_PROPERTY_COMMON_COMMAND_ID
    global WPD_PROPERTY_COMMON_HRESULT
    global WPD_PROPERTY_MTP_EXT_OPERATION_CODE, WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS
    global WPD_PROPERTY_MTP_EXT_RESPONSE_CODE, WPD_PROPERTY_MTP_EXT_RESPONSE_PARAMS
    global WPD_PROPERTY_MTP_EXT_VENDOR_OPERATION_CODES
    global WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE
    global WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ
    global WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ
    global WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE
    global WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_WRITTEN
    global WPD_PROPERTY_MTP_EXT_TRANSFER_DATA
    global WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE
    global WPD_PROPERTY_MTP_EXT_EVENT_PARAMS
    global WPD_RESOURCE_DEFAULT
    global WPD_DEVICE_FIRMWARE_VERSION, WPD_DEVICE_MANUFACTURER, WPD_DEVICE_MODEL
    global WPD_DEVICE_SERIAL_NUMBER, WPD_DEVICE_FRIENDLY_NAME, WPD_DEVICE_PROTOCOL
    global WPD_EVENT_PARAMETER_EVENT_ID

    if sys.platform != "win32":
        raise TransportError("Windows WPD transport requires Windows (win32).")

    with _com_lock:
        if not _KEYS_INITIALIZED:
            if "comtypes" not in sys.modules and not hasattr(sys, "coinit_flags"):
                sys.coinit_flags = 0  # COINIT_MULTITHREADED
            import comtypes  # type: ignore
            import comtypes.client  # type: ignore

            _comtypes = comtypes
            _comtypes_client = comtypes.client
            _ensure_coinit()

            _wpd_api = comtypes.client.GetModule("PortableDeviceApi.dll")
            _wpd_types = comtypes.client.GetModule("PortableDeviceTypes.dll")

            _ole32 = ctypes.windll.ole32
            _ole32.CoTaskMemFree.argtypes = [c_void_p]
            _ole32.CoTaskMemFree.restype = None

            WPD_CLIENT_NAME = _pkey(_GUID_CLIENT_INFO, 2)
            WPD_CLIENT_MAJOR_VERSION = _pkey(_GUID_CLIENT_INFO, 3)
            WPD_CLIENT_MINOR_VERSION = _pkey(_GUID_CLIENT_INFO, 4)
            WPD_CLIENT_REVISION = _pkey(_GUID_CLIENT_INFO, 5)
            WPD_CLIENT_DESIRED_ACCESS = _pkey(_GUID_CLIENT_INFO, 9)

            WPD_PROPERTY_COMMON_COMMAND_CATEGORY = _pkey(_GUID_COMMON, 1001)
            WPD_PROPERTY_COMMON_COMMAND_ID = _pkey(_GUID_COMMON, 1002)
            WPD_PROPERTY_COMMON_HRESULT = _pkey(_GUID_COMMON, 1003)

            WPD_PROPERTY_MTP_EXT_OPERATION_CODE = _pkey(_GUID_MTP_EXT, 1001)
            WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS = _pkey(_GUID_MTP_EXT, 1002)
            WPD_PROPERTY_MTP_EXT_RESPONSE_CODE = _pkey(_GUID_MTP_EXT, 1003)
            WPD_PROPERTY_MTP_EXT_RESPONSE_PARAMS = _pkey(_GUID_MTP_EXT, 1004)
            WPD_PROPERTY_MTP_EXT_VENDOR_OPERATION_CODES = _pkey(_GUID_MTP_EXT, 1005)
            WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT = _pkey(_GUID_MTP_EXT, 1006)
            WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE = _pkey(_GUID_MTP_EXT, 1007)
            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ = _pkey(_GUID_MTP_EXT, 1008)
            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ = _pkey(_GUID_MTP_EXT, 1009)
            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE = _pkey(_GUID_MTP_EXT, 1010)
            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_WRITTEN = _pkey(_GUID_MTP_EXT, 1011)
            WPD_PROPERTY_MTP_EXT_TRANSFER_DATA = _pkey(_GUID_MTP_EXT, 1012)
            WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE = _pkey(_GUID_MTP_EXT, 1013)
            WPD_PROPERTY_MTP_EXT_EVENT_PARAMS = _pkey(_GUID_MTP_EXT_EVENT, 1011)

            WPD_RESOURCE_DEFAULT = _pkey("{E81E79BE-34F0-41BF-B53F-F1A06AE87842}", 0, _wpd_api)

            WPD_DEVICE_FIRMWARE_VERSION = _pkey(_GUID_DEV_PROPS, 2)
            WPD_DEVICE_MANUFACTURER = _pkey(_GUID_DEV_PROPS, 7)
            WPD_DEVICE_MODEL = _pkey(_GUID_DEV_PROPS, 8)
            WPD_DEVICE_SERIAL_NUMBER = _pkey(_GUID_DEV_PROPS, 9)
            WPD_DEVICE_FRIENDLY_NAME = _pkey(_GUID_DEV_PROPS, 12)
            WPD_DEVICE_PROTOCOL = _pkey(_GUID_DEV_PROPS, 14)

            WPD_EVENT_PARAMETER_EVENT_ID = _pkey(_GUID_EVENT_PARAMS, 3)

            _KEYS_INITIALIZED = True
        else:
            _ensure_coinit()


def decode_wpd_event_guid(
    guid_str: str,
    params: Sequence[int] = (),
    timestamp: float | None = None,
    source: str = "wpd",
) -> CameraEvent:
    """Decode a WPD event GUID (including MTP vendor-extended events) into CameraEvent.

    Windows maps 16-bit MTP vendor event codes into the upper 16 bits of
    WPD_EVENT_MTP_VENDOR_EXTENDED_EVENTS: `{XXXX0000-5738-4FF2-8445-BE3126691059}`.
    """
    ts = time.time() if timestamp is None else timestamp
    norm = guid_str.strip().upper()
    if not norm.startswith("{"):
        norm = "{" + norm + "}"
    param_list = [int(p) for p in params]

    if norm == WPD_EVENT_DEVICE_REMOVED:
        return CameraEvent(
            kind="disconnected",
            event_guid=norm,
            params=param_list,
            timestamp=ts,
            source=source,
        )
    if norm == WPD_EVENT_OBJECT_ADDED:
        return CameraEvent(
            kind="object_added",
            event_guid=norm,
            params=param_list,
            timestamp=ts,
            source=source,
        )
    if norm == WPD_EVENT_OBJECT_REMOVED:
        return CameraEvent(
            kind="object_removed",
            event_guid=norm,
            params=param_list,
            timestamp=ts,
            source=source,
        )

    suffix_upper = WPD_EVENT_MTP_VENDOR_BASE_SUFFIX.upper() + "}"
    if norm.endswith(suffix_upper) and len(norm) == 38:
        try:
            data1 = int(norm[1:9], 16)
            opcode = (data1 >> 16) & 0xFFFF
        except ValueError:
            opcode = None

        if opcode == EC_SONY_OBJECT_ADDED:
            kind = "object_added"
        elif opcode == EC_SONY_OBJECT_REMOVED:
            kind = "object_removed"
        elif opcode == EC_SONY_PROPERTY_CHANGED:
            kind = "property_changed"
        elif opcode is not None:
            kind = "vendor_event"
        else:
            kind = "unknown"

        return CameraEvent(
            kind=kind,
            event_code=opcode,
            event_guid=norm,
            params=param_list,
            timestamp=ts,
            source=source,
        )

    return CameraEvent(
        kind="unknown",
        event_guid=norm,
        params=param_list,
        timestamp=ts,
        source=source,
    )


def _create_values():
    return _comtypes_client.CreateObject(
        _wpd_types.PortableDeviceValues,
        interface=_wpd_types.IPortableDeviceValues,
    )


def _create_propvar_collection(params: Sequence[int]):
    coll = _comtypes_client.CreateObject(
        _wpd_types.PortableDevicePropVariantCollection,
        interface=_wpd_types.IPortableDevicePropVariantCollection,
    )
    pv_type = _wpd_types.tag_inner_PROPVARIANT
    for val in params:
        raw = _PropVariantUI4()
        raw.vt = 19  # VT_UI4
        raw.ulVal = int(val) & 0xFFFFFFFF
        pv = ctypes.cast(byref(raw), POINTER(pv_type)).contents
        coll.Add(byref(pv))
    return coll


def _read_propvar_ui4_collection(coll) -> list[int]:
    count = c_ulong(0)
    coll.GetCount(byref(count))
    out: list[int] = []
    pv_type = _wpd_types.tag_inner_PROPVARIANT
    for i in range(count.value):
        pv = pv_type()
        coll.GetAt(i, byref(pv))
        raw = ctypes.cast(byref(pv), POINTER(_PropVariantUI4)).contents
        out.append(int(raw.ulVal))
    return out


def _get_device_string(mgr, dev_id: str, method_name: str) -> str:
    com_method = getattr(mgr, f"_IPortableDeviceManager__com_{method_name}")
    length = c_ulong(0)
    try:
        com_method(dev_id, None, byref(length))
        if length.value == 0:
            return ""
        buf = (ctypes.c_ushort * length.value)()
        com_method(dev_id, buf, byref(length))
        return ctypes.wstring_at(buf)
    except _comtypes.COMError:
        return ""


def list_wpd_devices() -> list[DeviceInfo]:
    """Enumerate all currently connected Windows Portable Devices."""
    _ensure_wpd()
    mgr = _comtypes_client.CreateObject(
        _wpd_api.PortableDeviceManager,
        interface=_wpd_api.IPortableDeviceManager,
    )
    count = c_ulong(0)
    mgr._IPortableDeviceManager__com_GetDevices(None, byref(count))
    if count.value == 0:
        return []

    dev_ids = (c_wchar_p * count.value)()
    mgr._IPortableDeviceManager__com_GetDevices(dev_ids, byref(count))

    devices: list[DeviceInfo] = []
    for i in range(count.value):
        dev_id = dev_ids[i]
        if not dev_id:
            continue
        devices.append(
            DeviceInfo(
                device_id=dev_id,
                friendly_name=_get_device_string(mgr, dev_id, "GetDeviceFriendlyName"),
                manufacturer=_get_device_string(mgr, dev_id, "GetDeviceManufacturer"),
                description=_get_device_string(mgr, dev_id, "GetDeviceDescription"),
            )
        )
    return devices


def find_sony_cameras(
    vid: str = "054c", pid: str | None = None, name_contains: str | None = None
) -> list[DeviceInfo]:
    """Return all connected Sony cameras matching the optional VID/PID/name filters."""
    vid_tag = f"vid_{vid.lower()}"
    pid_tag = f"pid_{pid.lower()}" if pid else None
    matches: list[DeviceInfo] = []

    for dev in list_wpd_devices():
        did = dev.device_id.lower()
        if vid_tag in did:
            if pid_tag and pid_tag not in did:
                continue
            if name_contains and name_contains.lower() not in dev.friendly_name.lower():
                continue
            matches.append(dev)
    return matches


def find_sony_camera(
    vid: str = "054c", pid: str | None = None, name_contains: str | None = None
) -> DeviceInfo | None:
    """Find the first connected Sony camera in WPD devices."""
    matches = find_sony_cameras(vid=vid, pid=pid, name_contains=name_contains)
    return matches[0] if matches else None


def _build_event_sink(callback: EventCallback):
    """Create a COM IPortableDeviceEventCallback sink forwarding to `callback`."""

    class _WPDEventCallback(_comtypes.COMObject):
        _com_interfaces_ = [_wpd_api.IPortableDeviceEventCallback]

        def OnEvent(self, pEventParameters):
            try:
                vals = pEventParameters.QueryInterface(_wpd_types.IPortableDeviceValues)
                guid_str = str(vals.GetGuidValue(WPD_EVENT_PARAMETER_EVENT_ID))
                params: list[int] = []
                try:
                    coll = vals.GetIPortableDevicePropVariantCollectionValue(
                        WPD_PROPERTY_MTP_EXT_EVENT_PARAMS
                    )
                    params = _read_propvar_ui4_collection(coll)
                except _comtypes.COMError:
                    pass
                event = decode_wpd_event_guid(guid_str, params=params, source="wpd")
                callback(event)
            except Exception:
                # Never raise an unhandled Python exception across the COM boundary
                pass
            return 0

    return _WPDEventCallback()


class WPDPTPTransport(PTPTransport):
    """Low-level PTP/MTP command and async event transport over Windows WPD."""

    def __init__(self, device_id: str | None = None, client_name: str = "LupineSDK"):
        _ensure_wpd()
        self._lock = threading.RLock()
        if device_id is None:
            info = find_sony_camera()
            if info is None:
                raise DeviceNotFoundError(
                    "No Sony WPD camera found. Ensure the camera is powered on "
                    "and USB Connection is set to PC Remote."
                )
            self.device_info = info
            device_id = info.device_id
        else:
            self.device_info = DeviceInfo(device_id, "", "", "")

        self.device_id = device_id
        self._client_name = client_name
        self._device: Any = None
        self._event_sinks: dict[Any, Any] = {}

    @property
    def is_open(self) -> bool:
        return self._device is not None

    def open(self) -> None:
        with self._lock:
            if self._device is not None:
                return
            _ensure_coinit()
            client_info = _create_values()
            client_info.SetStringValue(WPD_CLIENT_NAME, self._client_name)
            client_info.SetUnsignedIntegerValue(WPD_CLIENT_MAJOR_VERSION, 1)
            client_info.SetUnsignedIntegerValue(WPD_CLIENT_MINOR_VERSION, 0)
            client_info.SetUnsignedIntegerValue(WPD_CLIENT_REVISION, 0)
            client_info.SetUnsignedIntegerValue(
                WPD_CLIENT_DESIRED_ACCESS, GENERIC_READ | GENERIC_WRITE
            )

            device = _comtypes_client.CreateObject(
                _wpd_api.PortableDeviceFTM,
                interface=_wpd_api.IPortableDevice,
            )
            device.Open(self.device_id, client_info)
            self._device = device

    def close(self) -> None:
        with self._lock:
            if self._device is not None:
                for cookie in list(self._event_sinks):
                    try:
                        self._device.Unadvise(cookie)
                    except Exception:
                        pass
                self._event_sinks.clear()
                try:
                    self._device.Close()
                except Exception:
                    pass
                finally:
                    self._device = None

    def _require_open(self):
        if self._device is None:
            raise TransportError("Transport is not open. Call open() first.")
        return self._device

    def _translate_com_error(self, exc: Exception) -> TransportError:
        hresult = getattr(exc, "hresult", None)
        if hresult is None and getattr(exc, "args", None):
            arg0 = exc.args[0]
            if isinstance(arg0, int):
                hresult = arg0
        if hresult is not None and (hresult & 0xFFFFFFFF) in _DISCONNECTED_HRESULTS:
            return DisconnectedError(
                f"WPD camera disconnected or session shut down (0x{hresult & 0xFFFFFFFF:08X})"
            )
        return TransportError(f"WPD COM error: {exc}")

    def _send(self, params):
        _ensure_coinit()
        with self._lock:
            device = self._require_open()
            try:
                raw_results = device.SendCommand(0, params)
            except _comtypes.COMError as exc:
                raise self._translate_com_error(exc) from exc

            results = raw_results.QueryInterface(_wpd_types.IPortableDeviceValues)
            try:
                hr = results.GetErrorValue(WPD_PROPERTY_COMMON_HRESULT)
            except _comtypes.COMError:
                hr = 0
            if hr < 0:
                hr_u = hr & 0xFFFFFFFF
                if hr_u in _DISCONNECTED_HRESULTS:
                    raise DisconnectedError(
                        f"WPD SendCommand failed: device unavailable (HRESULT 0x{hr_u:08X})"
                    )
                raise PTPError(f"WPD SendCommand failed with HRESULT 0x{hr_u:08X}")
            return results

    def _base_command(self, cmd_id: int):
        params = _create_values()
        params.SetGuidValue(
            WPD_PROPERTY_COMMON_COMMAND_CATEGORY, _comtypes.GUID(_GUID_MTP_EXT)
        )
        params.SetUnsignedIntegerValue(WPD_PROPERTY_COMMON_COMMAND_ID, cmd_id)
        return params

    def _extract_response(self, results) -> tuple[int, list[int]]:
        rc = results.GetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_RESPONSE_CODE)
        try:
            coll = results.GetIPortableDevicePropVariantCollectionValue(
                WPD_PROPERTY_MTP_EXT_RESPONSE_PARAMS
            )
            rparams = _read_propvar_ui4_collection(coll)
        except _comtypes.COMError:
            rparams = []
        return int(rc), rparams

    def send_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command with no data phase."""
        with self._lock:
            params = self._base_command(CMD_MTP_EXT_EXECUTE_COMMAND_WITHOUT_DATA_PHASE)
            params.SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, opcode)
            params.SetIPortableDevicePropVariantCollectionValue(
                WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS,
                _create_propvar_collection(op_params),
            )
            results = self._send(params)
            return self._extract_response(results)

    def read_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, bytes, list[int]]:
        """Execute a PTP command that receives data from the camera."""
        with self._lock:
            params = self._base_command(CMD_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_READ)
            params.SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, opcode)
            params.SetIPortableDevicePropVariantCollectionValue(
                WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS,
                _create_propvar_collection(op_params),
            )
            results = self._send(params)

            context = results.GetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT)
            total_size = int(
                results.GetUnsignedLargeIntegerValue(
                    WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE
                )
            )
            # CRITICAL: Respect WPD's reported OPTIMAL_TRANSFER_BUFFER_SIZE (overriding upward
            # crashes WUDFHost.exe with HRESULT 0x802A0002).
            try:
                buf_size = int(
                    results.GetUnsignedIntegerValue(
                        WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE
                    )
                )
            except _comtypes.COMError:
                buf_size = 262144
            if buf_size <= 0:
                buf_size = 262144

            chunks: list[bytes] = []
            remaining = total_size
            unknown_size = total_size == 0xFFFFFFFF

            try:
                while unknown_size or remaining > 0:
                    to_read = buf_size if unknown_size else min(buf_size, remaining)
                    rparams = self._base_command(CMD_MTP_EXT_READ_DATA)
                    rparams.SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, context)
                    rparams.SetUnsignedIntegerValue(
                        WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_READ, to_read
                    )
                    dummy = (c_ubyte * to_read)()
                    rparams.SetBufferValue(
                        WPD_PROPERTY_MTP_EXT_TRANSFER_DATA, dummy, to_read
                    )
                    rres = self._send(rparams)

                    num_read = int(
                        rres.GetUnsignedIntegerValue(
                            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_READ
                        )
                    )
                    if num_read == 0:
                        break

                    ptr, cb = rres.GetBufferValue(WPD_PROPERTY_MTP_EXT_TRANSFER_DATA)
                    try:
                        chunks.append(ctypes.string_at(ptr, min(num_read, cb)))
                    finally:
                        if ptr:
                            _ole32.CoTaskMemFree(ptr)

                    if not unknown_size:
                        remaining -= num_read
            finally:
                end_params = self._base_command(CMD_MTP_EXT_END_DATA_TRANSFER)
                end_params.SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, context)
                end_res = self._send(end_params)

            rc, resp_params = self._extract_response(end_res)
            return rc, b"".join(chunks), resp_params

    def write_command(
        self, opcode: int, data: bytes, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command that sends data to the camera."""
        with self._lock:
            params = self._base_command(CMD_MTP_EXT_EXECUTE_COMMAND_WITH_DATA_TO_WRITE)
            params.SetUnsignedIntegerValue(WPD_PROPERTY_MTP_EXT_OPERATION_CODE, opcode)
            params.SetIPortableDevicePropVariantCollectionValue(
                WPD_PROPERTY_MTP_EXT_OPERATION_PARAMS,
                _create_propvar_collection(op_params),
            )
            params.SetUnsignedLargeIntegerValue(
                WPD_PROPERTY_MTP_EXT_TRANSFER_TOTAL_DATA_SIZE, len(data)
            )
            results = self._send(params)

            context = results.GetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT)
            try:
                buf_size = int(
                    results.GetUnsignedIntegerValue(
                        WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE
                    )
                )
            except _comtypes.COMError:
                buf_size = 262144
            if buf_size <= 0:
                buf_size = 262144

            offset = 0
            try:
                while offset < len(data):
                    chunk = data[offset : offset + buf_size]
                    wparams = self._base_command(CMD_MTP_EXT_WRITE_DATA)
                    wparams.SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, context)
                    wparams.SetUnsignedIntegerValue(
                        WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_TO_WRITE, len(chunk)
                    )
                    buf = (c_ubyte * len(chunk)).from_buffer_copy(chunk)
                    wparams.SetBufferValue(
                        WPD_PROPERTY_MTP_EXT_TRANSFER_DATA, buf, len(chunk)
                    )
                    wres = self._send(wparams)
                    written = int(
                        wres.GetUnsignedIntegerValue(
                            WPD_PROPERTY_MTP_EXT_TRANSFER_NUM_BYTES_WRITTEN
                        )
                    )
                    if written == 0:
                        raise PTPError("WPD wrote 0 bytes during data transfer")
                    offset += written
            finally:
                end_params = self._base_command(CMD_MTP_EXT_END_DATA_TRANSFER)
                end_params.SetStringValue(WPD_PROPERTY_MTP_EXT_TRANSFER_CONTEXT, context)
                end_res = self._send(end_params)

            return self._extract_response(end_res)

    def get_supported_vendor_opcodes(self) -> list[int]:
        """Query the camera's supported MTP/PTP vendor opcodes via WPD."""
        results = self._send(self._base_command(CMD_MTP_EXT_GET_SUPPORTED_VENDOR_OPCODES))
        coll = results.GetIPortableDevicePropVariantCollectionValue(
            WPD_PROPERTY_MTP_EXT_VENDOR_OPERATION_CODES
        )
        return _read_propvar_ui4_collection(coll)

    def get_device_metadata(self) -> dict[str, str]:
        """Read standard WPD device metadata (model, firmware, serial, protocol)."""
        _ensure_coinit()
        with self._lock:
            device = self._require_open()
            try:
                raw_vals = device.Content().Properties().GetValues("DEVICE", None)
            except _comtypes.COMError as exc:
                raise self._translate_com_error(exc) from exc
            vals = raw_vals.QueryInterface(_wpd_types.IPortableDeviceValues)
            fields = {
                "friendly_name": WPD_DEVICE_FRIENDLY_NAME,
                "manufacturer": WPD_DEVICE_MANUFACTURER,
                "model": WPD_DEVICE_MODEL,
                "serial_number": WPD_DEVICE_SERIAL_NUMBER,
                "firmware_version": WPD_DEVICE_FIRMWARE_VERSION,
                "protocol": WPD_DEVICE_PROTOCOL,
            }
            meta: dict[str, str] = {"device_id": self.device_id}
            for name, key in fields.items():
                try:
                    meta[name] = vals.GetStringValue(key)
                except _comtypes.COMError:
                    pass
            return meta

    def subscribe_events(self, callback: EventCallback) -> Any:
        """Register an async WPD event sink via IPortableDevice::Advise."""
        _ensure_coinit()
        with self._lock:
            device = self._require_open()
            sink = _build_event_sink(callback)
            try:
                cookie = device.Advise(0, sink, None)
            except _comtypes.COMError as exc:
                raise self._translate_com_error(exc) from exc
            # Retain strong reference to sink until Unadvise
            self._event_sinks[cookie] = sink
            return cookie

    def unsubscribe_events(self, token: Any) -> None:
        """Unregister a WPD event sink via IPortableDevice::Unadvise."""
        _ensure_coinit()
        with self._lock:
            sink = self._event_sinks.pop(token, None)
            if self._device is not None and token is not None:
                try:
                    self._device.Unadvise(token)
                except _comtypes.COMError:
                    pass
            del sink

    def pump_events(self, timeout: float = 0.05) -> None:
        """Pump STA COM messages when running on STA; MTA threads sleep cleanly."""
        if getattr(sys, "coinit_flags", None) == 0:
            if timeout > 0:
                time.sleep(timeout)
            return
        if _comtypes_client is not None:
            try:
                _comtypes_client.PumpEvents(timeout)
            except Exception:
                time.sleep(timeout)

    def read_wpd_object_resource(self, object_id: str) -> bytes:
        """Read a WPD object's default resource stream (fallback for standard objects)."""
        _ensure_coinit()
        with self._lock:
            device = self._require_open()
            content = device.Content()
            resources = content.Transfer()
            optimal_buf, stream = resources.GetStream(
                object_id,
                WPD_RESOURCE_DEFAULT,
                0,
            )
            chunk_size = int(optimal_buf) if optimal_buf else 262144
            chunks: list[bytes] = []
            while True:
                data, read_len = stream.RemoteRead(chunk_size)
                if not read_len:
                    break
                chunks.append(bytes(data[:read_len]))
            return b"".join(chunks)
