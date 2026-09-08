"""Keep credentials and run evidence outside the checked-in harness."""

import os
from pathlib import Path


def run_root() -> Path:
    value = os.environ.get("CAPACITY_RUN_DIR")
    if not value:
        # Importing pure parsers in unit tests never opens an ambient runtime.
        return Path("/nonexistent/capacity-unconfigured")
    root = Path(value)
    if not root.is_absolute():
        raise ValueError("CAPACITY_RUN_DIR must be an absolute run directory")
    return root
