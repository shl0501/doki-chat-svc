"""코드가 소유하는 챕터 턴 예산 — 저작된 모든 챕터가 같은 세 슬롯 여정 예산을 쓴다.

정본: `docs/superpowers/plans/2026-08-27-settlement-only-finalize.md`.

콘텐츠 정의의 `runtime.turnLimit`은 호환을 위해 계속 파싱·검증되지만 서빙 권위는
아니다 — 서빙 값은 여기 상수 하나뿐이며 챕터 ID로 분기하지 않는다.
"""

from __future__ import annotations

from typing import Final

CHAPTER_TURN_LIMIT: Final[int] = 10

__all__ = ["CHAPTER_TURN_LIMIT"]
