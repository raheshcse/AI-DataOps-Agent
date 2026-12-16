"""Compatibility alias (Phase 10.1 closeout): this logic lives in :mod:`app.assistant.context` (one implementation)."""

import sys

from app.assistant import context as _impl

sys.modules[__name__] = _impl
