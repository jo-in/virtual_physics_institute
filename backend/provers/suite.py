"""Transitional compatibility alias for `backend.domains.physics.verifiers.suite`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from backend.domains.physics.verifiers import suite as _impl

if TYPE_CHECKING:
    from backend.domains.physics.verifiers.suite import (  # noqa: F401
        DEFAULT_MAX_CONCURRENT_VERIFICATIONS,
        VERIFICATION_QUEUE_WARN_SECONDS,
        detect_prover_toolchains,
        get_max_concurrent_verifications,
        get_verification_semaphore,
        logger,
        reset_verification_semaphore,
        run_verification_suite,
        run_verification_suite_async,
    )

sys.modules[__name__] = _impl
