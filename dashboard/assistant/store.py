"""Compatibility alias (Phase 10.1 closeout): this logic lives in :mod:`app.assistant.store` (one implementation)."""

import sys

from app.assistant import store as _impl

sys.modules[__name__] = _impl
