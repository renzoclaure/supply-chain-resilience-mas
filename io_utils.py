"""Small, bounded helpers for reliable experiment-file publication on Windows."""

import json
from pathlib import Path
from time import sleep


REPLACE_ATTEMPTS = 6
REPLACE_DELAY_SECONDS = 0.05


def replace_with_retry(source, target):
    """Replace one file, retrying only transient Windows permission failures."""
    source, target = Path(source), Path(target)
    for attempt in range(REPLACE_ATTEMPTS):
        try:
            source.replace(target)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS - 1:
                raise
            sleep(REPLACE_DELAY_SECONDS * (2 ** attempt))


def atomic_write_json(path, value):
    """Publish a complete JSON document without exposing a partially written target."""
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=2, allow_nan=False)
    replace_with_retry(temporary, path)
