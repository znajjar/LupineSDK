"""Backwards-compatibility shim — use `lupine.transport.wpd`."""

from lupine.exceptions import PTPError  # noqa: F401
from lupine.transport.wpd import *  # noqa: F401, F403
