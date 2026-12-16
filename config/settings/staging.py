"""Staging — production topology, relaxed enough to debug."""

from .base import env
from .production import *  # noqa: F403

DEBUG = False
PLATFORM_NAME = "CPS Assess (Staging)"

# Staging holds restored production data; the share endpoints must behave
# identically, but a shorter share TTL limits accidental exposure.
SHARE_LINK_MAX_DAYS = env.int("SHARE_LINK_MAX_DAYS", default=7)
