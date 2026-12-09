"""Check that a project's README setup instructions actually work.

The supported Python API is :func:`run_check` with :class:`CheckOptions`.
The command-line interface is available separately as ``firstrun``.
"""

from .checker import CheckOptions, run_check
from .models import (
    Classification,
    Diagnosis,
    Report,
    Status,
    Step,
    StepResult,
)

__version__ = "0.1.1"

__all__ = [
    "__version__",
    "CheckOptions",
    "run_check",
    "Classification",
    "Diagnosis",
    "Report",
    "Status",
    "Step",
    "StepResult",
]
