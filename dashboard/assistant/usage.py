"""Moved to `app.assistant.usage` (Phase 10.1): the assistant's intelligence lives in the backend. This alias keeps existing imports,
attribute access and test monkeypatching working; there is no second implementation."""
import sys

from app.assistant import usage as _impl

sys.modules[__name__] = _impl
