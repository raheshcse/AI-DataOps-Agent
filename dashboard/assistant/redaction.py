"""Moved to `app.assistant.redaction` (Phase 10.1): the assistant's intelligence lives in the backend. This alias keeps existing imports,
attribute access and test monkeypatching working; there is no second implementation."""
import sys

from app.assistant import redaction as _impl

sys.modules[__name__] = _impl
