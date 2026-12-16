"""Moved to `app.assistant.router` (Phase 10.1): the deterministic message router is shared by the server and the dashboard. This alias
keeps existing imports, attribute access and test monkeypatching working; there is no second implementation."""
import sys

from app.assistant import router as _impl

sys.modules[__name__] = _impl
