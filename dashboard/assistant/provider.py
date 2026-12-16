"""Moved to `app.assistant.provider` (Phase 10.1): the assistant's intelligence lives in the backend. This alias keeps existing imports,
attribute access and test monkeypatching working; there is no second implementation."""
import sys

from app.assistant import provider as _impl

sys.modules[__name__] = _impl
