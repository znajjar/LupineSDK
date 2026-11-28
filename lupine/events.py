"""Thread-safe EventBus and hybrid WPD-push + property-diff EventMonitor."""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from typing import Callable, Literal

from .exceptions import DisconnectedError
from .protocol.opcodes import EC_SONY_PROPERTY_CHANGED
from .protocol.properties import CameraProperty
from .transport.base import CameraEvent, EventCallback

EventMode = Literal["auto", "wpd", "usb", "push", "poll", "hybrid"]


class EventBus:
    """Thread-safe publish/subscribe event dispatcher with exception isolation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._listeners: dict[str, list[EventCallback]] = defaultdict(list)

    def on(self, event_kind: str, callback: EventCallback) -> Callable[[], None]:
        """Subscribe `callback` to `event_kind` (or '*' for all events). Returns an unsubscribe callable."""
        with self._lock:
            if callback not in self._listeners[event_kind]:
                self._listeners[event_kind].append(callback)
        return lambda: self.off(event_kind, callback)

    def off(self, event_kind: str, callback: EventCallback) -> None:
        """Remove `callback` from `event_kind`."""
        with self._lock:
            lst = self._listeners.get(event_kind)
            if lst and callback in lst:
                lst.remove(callback)

    def once(self, event_kind: str, callback: EventCallback) -> Callable[[], None]:
        """Subscribe `callback` for a single event emission, then automatically unsubscribe."""

        def _wrapper(ev: CameraEvent) -> None:
            self.off(event_kind, _wrapper)
            callback(ev)

        return self.on(event_kind, _wrapper)

    def emit(self, event: CameraEvent) -> None:
        """Dispatch `event` to matching kind listeners and wildcard '*' listeners."""
        with self._lock:
            targets = list(self._listeners.get(event.kind, ()))
            if event.kind != "*":
                targets.extend(self._listeners.get("*", ()))
        for cb in targets:
            try:
                cb(event)
            except Exception:
                # Isolate user callback failures so other listeners keep running
                pass


class EventMonitor:
    """Hybrid monitor combining native WPD Advise push callbacks with property-diff polling."""

    def __init__(
        self,
        camera,
        bus: EventBus | None = None,
        mode: EventMode = "hybrid",
        poll_interval: float = 0.25,
        dedup_window: float = 0.25,
    ) -> None:
        self.camera = camera
        self.bus = bus or EventBus()
        self.mode = mode
        self.poll_interval = poll_interval
        self.dedup_window = dedup_window

        self._lock = threading.RLock()
        self._running = False
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._wpd_token = None
        self._last_props: dict[int, CameraProperty] = {}
        self._recent_prop_events: dict[int, float] = {}

    @property
    def is_running(self) -> bool:
        return self._running

    def _should_use_wpd(self) -> bool:
        return self.mode in ("auto", "wpd", "usb", "push", "hybrid")

    def _should_use_poll(self) -> bool:
        return self.mode in ("poll", "hybrid")

    def _handle_wpd_event(self, event: CameraEvent) -> None:
        now = event.timestamp or time.time()
        if event.kind == "property_changed":
            for code in event.params:
                self._recent_prop_events[code] = now
        self.bus.emit(event)

    def start(self) -> None:
        with self._lock:
            if self._running:
                return
            self._stop_event.clear()
            self._last_props = dict(self.camera.get_all_properties())

            if self._should_use_wpd():
                try:
                    self._wpd_token = self.camera.transport.subscribe_events(
                        self._handle_wpd_event
                    )
                except NotImplementedError:
                    if self.mode in ("wpd", "usb", "push"):
                        raise

            self._running = True
            if self._should_use_poll() or self._wpd_token is not None:
                self._thread = threading.Thread(
                    target=self._run_loop, name="LupineEventMonitor", daemon=True
                )
                self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            token = self._wpd_token
            self._wpd_token = None

        # Join worker thread BEFORE Unadvise so background loop never races Unadvise
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        if token is not None:
            try:
                self.camera.transport.unsubscribe_events(token)
            except Exception:
                pass

    def __enter__(self) -> "EventMonitor":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    def poll_once(self) -> list[CameraEvent]:
        """Perform a single property-diff poll step and emit any changed properties."""
        emitted: list[CameraEvent] = []
        try:
            current = self.camera.get_all_properties()
        except DisconnectedError as exc:
            ev = CameraEvent(
                kind="disconnected",
                timestamp=time.time(),
                source="poll",
                data={"error": str(exc)},
            )
            self.bus.emit(ev)
            self._stop_event.set()
            return [ev]

        now = time.time()
        for code, prop in current.items():
            if prop.is_control:
                continue
            prev = self._last_props.get(code)
            if prev is None or prev.value == prop.value:
                continue

            last_push = self._recent_prop_events.get(code)
            if last_push is not None and (now - last_push) < self.dedup_window:
                # Already emitted by native WPD Advise push within dedup window
                continue

            self._recent_prop_events[code] = now
            ev = CameraEvent(
                kind="property_changed",
                event_code=EC_SONY_PROPERTY_CHANGED,
                params=[code],
                timestamp=now,
                source="poll",
                data={
                    "code": f"0x{code:04X}",
                    "code_int": code,
                    "name": prop.name,
                    "old_value": prev.value,
                    "new_value": prop.value,
                    "old_formatted": prev.formatted,
                    "new_formatted": prop.formatted,
                },
            )
            emitted.append(ev)
            self.bus.emit(ev)

        self._last_props = dict(current)
        return emitted

    def _run_loop(self) -> None:
        import sys

        needs_pump = sys.platform == "win32" and getattr(sys, "coinit_flags", None) != 0
        while not self._stop_event.is_set():
            if self._wpd_token is not None and needs_pump:
                try:
                    self.camera.transport.pump_events(min(0.05, self.poll_interval))
                except Exception:
                    pass
            if self._should_use_poll() and not self._stop_event.is_set():
                try:
                    self.poll_once()
                except Exception:
                    pass
            self._stop_event.wait(self.poll_interval)
