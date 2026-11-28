"""Tests for WPD async event decoding, EventBus, and hybrid EventMonitor."""

from __future__ import annotations

import time

from lupine import (
    CameraEvent,
    EventBus,
    LupineCamera,
    MockPTPTransport,
    decode_wpd_event_guid,
)
from lupine.transport.wpd import (
    WPD_EVENT_DEVICE_REMOVED,
    WPD_EVENT_OBJECT_ADDED,
)


def test_decode_wpd_event_guid():
    ev_prop = decode_wpd_event_guid("{C2030000-5738-4FF2-8445-BE3126691059}", params=[0xD210])
    assert ev_prop.kind == "property_changed"
    assert ev_prop.event_code == 0xC203
    assert ev_prop.params == [0xD210]

    ev_add = decode_wpd_event_guid("{C2010000-5738-4FF2-8445-BE3126691059}", params=[0xFFFFC001])
    assert ev_add.kind == "object_added"
    assert ev_add.event_code == 0xC201

    ev_rem = decode_wpd_event_guid("{C2020000-5738-4FF2-8445-BE3126691059}")
    assert ev_rem.kind == "object_removed"
    assert ev_rem.event_code == 0xC202

    ev_disc = decode_wpd_event_guid(WPD_EVENT_DEVICE_REMOVED)
    assert ev_disc.kind == "disconnected"

    ev_std_add = decode_wpd_event_guid(WPD_EVENT_OBJECT_ADDED)
    assert ev_std_add.kind == "object_added"


def test_event_bus_pub_sub_once_and_exception_isolation():
    bus = EventBus()
    seen: list[str] = []

    def bad_cb(_ev):
        raise RuntimeError("boom")

    unsub = bus.on("property_changed", bad_cb)
    bus.on("*", lambda ev: seen.append(f"*:{ev.kind}"))
    bus.once("object_added", lambda ev: seen.append(f"once:{ev.kind}"))

    bus.emit(CameraEvent(kind="property_changed"))
    bus.emit(CameraEvent(kind="object_added"))
    bus.emit(CameraEvent(kind="object_added"))
    unsub()

    assert seen == ["*:property_changed", "once:object_added", "*:object_added", "*:object_added"]


def test_event_monitor_hybrid_dedup_and_disconnect(cam: LupineCamera, mock_transport: MockPTPTransport):
    received: list[CameraEvent] = []
    cam.on("*", received.append)

    with cam.monitor_events(mode="hybrid", poll_interval=0.05) as mon:
        # Property write triggers mock push event (0xC203); poll_once should deduplicate it
        cam.set_wb_gm_shift("M1")
        time.sleep(0.1)
        prop_events = [e for e in received if e.kind == "property_changed"]
        assert len(prop_events) == 1

        # Simulate silent property change not pushed over WPD -> poll catches it
        mock_transport._props[0xD203].value = 2
        polled = mon.poll_once()
        assert any(e.source == "poll" and e.data.get("name") == "image_size" for e in polled)

        # Simulate camera disconnect
        mock_transport.simulate_disconnect()
        time.sleep(0.05)
        assert any(e.kind == "disconnected" for e in received)
