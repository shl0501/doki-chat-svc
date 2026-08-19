"""서빙 wire 스냅샷 fixture 재생성.

    uv run python scripts/freeze_served_wire.py

wire(코드·콘텐츠 어느 쪽이든)가 의도적으로 바뀐 PR에서만 실행하고, 결과 diff를 PR에 포함한다.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tests.support.served_wire import FIXTURE_PATH, write_fixture  # noqa: E402

if __name__ == "__main__":
    write_fixture()
    print(f"wrote {FIXTURE_PATH.relative_to(ROOT)}")
