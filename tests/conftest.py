"""Shared fixtures for Lupine SDK tests, seeded from real ILCE-7M3 artifacts."""

from __future__ import annotations

from pathlib import Path

import pytest

from lupine import LupineCamera, MockPTPTransport

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
BASELINE_BACKUP = FIXTURES_DIR / "a7iii_sample_backup.json"
SAMPLE_CAPTURE = FIXTURES_DIR / "sample_sony.jpg"


@pytest.fixture
def mock_transport() -> MockPTPTransport:
    sample_jpeg = SAMPLE_CAPTURE.read_bytes() if SAMPLE_CAPTURE.exists() else None
    if BASELINE_BACKUP.exists():
        return MockPTPTransport.from_backup(BASELINE_BACKUP, sample_jpeg=sample_jpeg)
    return MockPTPTransport(sample_jpeg=sample_jpeg)


@pytest.fixture
def cam(mock_transport: MockPTPTransport) -> LupineCamera:
    camera = LupineCamera(transport=mock_transport)
    camera.connect(ready_timeout=0.5)
    yield camera
    camera.disconnect()
