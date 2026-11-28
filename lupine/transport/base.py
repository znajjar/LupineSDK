"""Abstract transport contract and shared transport data structures."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence


@dataclass
class DeviceInfo:
    """Connected portable camera device metadata."""

    device_id: str
    friendly_name: str
    manufacturer: str
    description: str


# Keep legacy alias
WPDDeviceInfo = DeviceInfo


@dataclass
class CameraEvent:
    """Normalized camera event emitted by WPD push callbacks or property-diff polling."""

    kind: str  # object_added | object_removed | property_changed | disconnected | vendor_event | unknown
    event_code: int | None = None
    event_guid: str | None = None
    params: list[int] = field(default_factory=list)
    timestamp: float = 0.0
    source: str = "wpd"  # wpd | poll | mock
    data: dict[str, Any] = field(default_factory=dict)


EventCallback = Callable[[CameraEvent], None]


class PTPTransport(ABC):
    """Abstract PTP/SDIO transport backend."""

    device_info: DeviceInfo

    @property
    @abstractmethod
    def is_open(self) -> bool:
        """Return True if the transport session is open."""

    @abstractmethod
    def open(self) -> None:
        """Open a session to the camera device."""

    @abstractmethod
    def close(self) -> None:
        """Close the transport session."""

    def __enter__(self) -> "PTPTransport":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @abstractmethod
    def send_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command with no data phase."""

    @abstractmethod
    def read_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, bytes, list[int]]:
        """Execute a PTP command with an inbound (device -> host) data phase."""

    @abstractmethod
    def write_command(
        self, opcode: int, data: bytes, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        """Execute a PTP command with an outbound (host -> device) data phase."""

    @abstractmethod
    def get_supported_vendor_opcodes(self) -> list[int]:
        """Query supported vendor-extended PTP opcodes."""

    @abstractmethod
    def get_device_metadata(self) -> dict[str, str]:
        """Read standard device metadata (model, manufacturer, serial, etc.)."""

    def subscribe_events(self, callback: EventCallback) -> Any:
        """Subscribe to asynchronous device events; returns an opaque token."""
        raise NotImplementedError("This transport does not support push event subscriptions.")

    def unsubscribe_events(self, token: Any) -> None:
        """Unsubscribe from asynchronous device events."""

    def pump_events(self, timeout: float = 0.05) -> None:
        """Pump pending OS event messages on the calling thread if required."""
