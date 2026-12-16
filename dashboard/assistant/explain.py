"""Compatibility alias (Phase 10.1 closeout): the grounded-explanation logic lives in :mod:`app.assistant.explain`.

This path keeps working for existing imports and monkeypatching; there is one implementation."""

import sys

from app.assistant import explain as _impl

sys.modules[__name__] = _impl
