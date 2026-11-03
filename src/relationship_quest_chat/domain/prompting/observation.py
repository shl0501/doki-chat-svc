"""턴 단위 카메라 관찰(observation-contract-v1)을 검증하고 대화 프롬프트 블록으로 렌더한다.

관찰은 기기가 사용자의 발화를 확정한 순간의 사실(닫힌 키 어휘)이다. chat-svc는 이것을
참고 블록 하나로만 쓰고 어디에도 남기지 않는다 — 대화 기록·생성 작업·평가·정산·로그에 넣지
않는다. 어휘·문구는 `resources/observation_contract_v1.json`에 vendoring한 계약 사본이 정본이다.

검증은 방어적이다. 이상한 입력은 턴을 실패시키지 않고 버린다: `v`가 1이 아니거나 구조가
깨졌으면 관찰 전체를, 모르는 키나 필수 필드가 깨진 항목은 그 항목만 버린다.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from typing import Any

from relationship_quest_chat.domain.content.aggregates import DEFAULT_CONTENT_LOCALE

#: 패키지에 함께 실리는 고정 자산(package-data)이다. `data/`의 versioned 콘텐츠와 달리 파일
#: 레지스트리가 아니라 코드와 같이 배포되는 어휘라서 domain이 패키지 리소스로 직접 읽는다.
_RESOURCE = "resources/observation_contract_v1.json"

#: 블록 전체 줄 수 상한(머리글·안내 포함). 항목 줄은 이 값에서 두 줄을 뺀 만큼만 렌더한다.
MAX_BLOCK_LINES = 12
_PREAMBLE_LINES = 2
#: 방어적 상한. 계약은 12개지만 이보다 큰 배열은 구조가 깨진 것으로 보고 전체를 버린다.
_MAX_RAW_ITEMS = 64
_COUNT_5M_RANGE = (2, 20)
_GAP_S_RANGE = (5, 3600)
#: 관찰이 단독이어야 하는 status. 다른 사람이 화면에 있으면 누구에 대해서도 말하지 않는다.
_MULTIPLE_PEOPLE = "status.multiple_people"
_ABSENT = "presence.absent"
_ABSENT_EXCLUDES = frozenset({"face", "eyes", "brows", "head", "hand", "hands", "body", "position"})
#: 캐릭터가 사용자 행동을 보고 먼저 건넨 한마디(aside). Platform API 가 저장해 두었다가 다음 턴
#: 관찰의 `asides` 로 싣는다. 기기가 보낸 값이 아니라 서버가 만든 값이지만 같은 방어적 검증을 한다.
_MAX_ASIDES = 3
_MAX_ASIDE_CHARS = 200
#: 계약(vendored JSON) 밖의 문구라 코드에 둔다. 이미 반응했으니 같은 반응을 되풀이하지 않게 한다.
_REACTED_TEMPLATE = {
    "ko": '이걸 보고 네가 먼저 "{text}"라고 말했음(같은 반응을 되풀이하지 말 것)',
    "en": 'you already reacted to this first by saying "{text}" (do not repeat that reaction)',
    "ja": "これを見てあなたが先に「{text}」と言った（同じ反応を繰り返さないこと）",
    "hi": 'इसे देखकर तुमने पहले ही "{text}" कहा था (वही प्रतिक्रिया न दोहराएँ)',
    "es": 'al ver esto ya reaccionaste primero diciendo "{text}" (no repitas esa reacción)',
    "yue": "見到呢個，你已經先講咗「{text}」（唔好重複同一個反應）",
}


@dataclass(frozen=True, slots=True)
class ObservationItem:
    """검증을 통과한 관찰 항목 하나. 메모리에서만 산다."""

    key: str
    ago_s: float
    for_s: float | None = None
    side: str | None = None
    where: str | None = None
    weak: bool = False
    count_5m: int | None = None
    gap_s: int | None = None
    repeat: bool = False
    #: 캐릭터가 이 행동을 보고 먼저 건넨 말. 있으면 프롬프트에 '이미 반응했음'으로 렌더한다.
    reacted: str | None = None


@lru_cache(maxsize=1)
def observation_vocabulary() -> dict[str, Any]:
    return json.loads(files(__package__).joinpath(_RESOURCE).read_text(encoding="utf-8"))


def observation_block_headers() -> tuple[str, ...]:
    """모든 언어의 블록 머리글. 추적(Langfuse) 마스킹이 블록을 알아보는 표지다."""

    return tuple(observation_vocabulary()["render_templates"]["block_header"].values())


def is_observation_block(text: str) -> bool:
    return any(header in text for header in observation_block_headers())


def _number(value: object) -> float | None:
    # bool은 int의 하위 타입이라 먼저 거른다.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _integer(value: object, bounds: tuple[int, int]) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if bounds[0] <= value <= bounds[1] else None


def _parse_item(raw: object, vocabulary: dict[str, Any]) -> ObservationItem | None:
    if not isinstance(raw, dict):
        return None
    key = raw.get("key")
    spec = vocabulary["keys"].get(key) if isinstance(key, str) else None
    if spec is None:
        return None
    limits = vocabulary["limits"]
    ago_s = _number(raw.get("ago_s"))
    if ago_s is None or not 0.0 <= ago_s <= limits["ago_s_max"]:
        return None
    fields = spec.get("fields", ())
    for_s = None
    if spec["kind"] != "event":
        value = _number(raw.get("for_s"))
        if value is not None and value >= 0.0:
            for_s = min(value, limits["for_s_max"])
    side = raw.get("side") if "side" in fields else None
    if side not in vocabulary["side"]:
        side = None
    where = raw.get("where") if "where" in fields else None
    if where not in vocabulary["where"]:
        where = None
    count_5m = (
        _integer(raw.get("count_5m"), _COUNT_5M_RANGE) if spec.get("countable") else None
    )
    gap_s = _integer(raw.get("gap_s"), _GAP_S_RANGE) if "gap_s" in fields else None
    return ObservationItem(
        key=key,
        ago_s=ago_s,
        for_s=for_s,
        side=side,
        where=where,
        weak=raw.get("weak") is True,
        count_5m=count_5m,
        gap_s=gap_s,
        repeat=raw.get("repeat") is True,
    )


def parse_turn_observation(raw: object) -> tuple[ObservationItem, ...]:
    """wire의 `observation`을 다시 검증한다. 무엇이 오든 예외를 내지 않는다.

    렌더할 것이 없으면(관찰 없음·카메라 off/denied·항목 없음·구조 오류) 빈 튜플이다.
    """

    try:
        return _parse_turn_observation(raw)
    except Exception:
        return ()


def _parse_turn_observation(raw: object) -> tuple[ObservationItem, ...]:
    if not isinstance(raw, dict):
        return ()
    version = raw.get("v")
    if isinstance(version, bool) or version != 1 or not isinstance(version, int):
        return ()
    vocabulary = observation_vocabulary()
    asides = _parse_asides(raw.get("asides"), vocabulary)
    items = raw.get("items") if raw.get("camera") == "on" else []
    if not isinstance(items, list) or len(items) > _MAX_RAW_ITEMS:
        return ()
    parsed: list[ObservationItem] = []
    seen: set[tuple[str, str | None]] = set()
    for entry in items:
        item = _parse_item(entry, vocabulary)
        if item is None or (item.key, item.side) in seen:
            continue
        seen.add((item.key, item.side))
        parsed.append(item)
    parsed = _attach_asides(parsed, asides)
    if any(item.key == _MULTIPLE_PEOPLE for item in parsed):
        return tuple(item for item in parsed if item.key == _MULTIPLE_PEOPLE)
    if any(item.key == _ABSENT for item in parsed):
        parsed = [item for item in parsed if _group(item.key) not in _ABSENT_EXCLUDES]
    ordered = _prioritized(parsed, vocabulary)
    # 먼저 건넨 말은 상한에 밀려 잘리지 않게 앞에 둔다(최대 _MAX_ASIDES 개).
    ordered = [item for item in ordered if item.reacted] + [
        item for item in ordered if not item.reacted
    ]
    return tuple(ordered[: vocabulary["limits"]["max_items"]])


def _parse_asides(raw: object, vocabulary: dict[str, Any]) -> list[ObservationItem]:
    if not isinstance(raw, list):
        return []
    out: list[ObservationItem] = []
    for entry in raw[:_MAX_ASIDES]:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not isinstance(key, str) or key not in vocabulary["keys"]:
            continue
        ago_s = _number(entry.get("ago_s"))
        text = entry.get("text")
        if ago_s is None or ago_s < 0 or not isinstance(text, str):
            continue
        text = " ".join(text.split()).replace('"', "'")[:_MAX_ASIDE_CHARS]
        if not text:
            continue
        out.append(ObservationItem(key=key, ago_s=min(ago_s, 3600.0), reacted=text))
    return out


def _attach_asides(
    items: list[ObservationItem], asides: list[ObservationItem]
) -> list[ObservationItem]:
    """같은 행동이 이번 관찰에도 있으면 그 항목에 붙이고, 없으면 따로 싣는다."""

    from dataclasses import replace

    out = list(items)
    for aside in asides:
        index = next(
            (i for i, item in enumerate(out) if item.key == aside.key and not item.reacted), None
        )
        if index is None:
            out.append(aside)
        else:
            out[index] = replace(out[index], reacted=aside.reacted)
    return out


def _group(key: str) -> str:
    return key.split(".", 1)[0]


def _prioritized(
    items: list[ObservationItem], vocabulary: dict[str, Any]
) -> list[ObservationItem]:
    order = {group: index for index, group in enumerate(vocabulary["group_priority"])}

    def rank(item: ObservationItem) -> tuple[int, int, float, float]:
        low = vocabulary["keys"][item.key]["confidence"] == "low" or item.weak
        return (
            order.get(_group(item.key), len(order)),
            1 if low else 0,
            item.ago_s,
            -(item.for_s or 0.0),
        )

    return sorted(items, key=rank)


def _locale(locale: str) -> str:
    templates = observation_vocabulary()["render_templates"]["block_header"]
    return locale if locale in templates else DEFAULT_CONTENT_LOCALE


def _fill(template: str, **values: object) -> str:
    return template.format(**values)


def render_observation_line(item: ObservationItem, locale: str) -> str:
    vocabulary = observation_vocabulary()
    lang = _locale(locale)
    templates = vocabulary["render_templates"]
    spec = vocabulary["keys"][item.key]
    fact = spec["text"][lang]
    if spec["confidence"] == "low" or item.weak:
        fact = _fill(templates["hedge"][lang], x=fact)
    side = vocabulary["side"][item.side][lang] if item.side else None
    where = vocabulary["where"][item.where][lang] if item.where else None
    if side and where:
        place = _fill(templates["side_where"][lang], side=side, where=where)
    else:
        place = side or where
    if place:
        fact += f"（{place}）" if lang == "ja" else f" ({place})"
    details: list[str] = []
    if spec["kind"] != "event" and item.for_s is not None and item.for_s >= 2:
        details.append(_fill(templates["for_s"][lang], n=math.floor(item.for_s)))
    if item.ago_s >= 1:
        details.append(_fill(templates["ago_s"][lang], n=math.floor(item.ago_s)))
    if item.count_5m is not None:
        details.append(_fill(templates["count_5m"][lang], n=item.count_5m))
    if item.gap_s is not None:
        details.append(_fill(templates["gap_s"][lang], n=item.gap_s))
    if item.reacted:
        template = _REACTED_TEMPLATE.get(lang, _REACTED_TEMPLATE["ko"])
        details.append(template.format(text=item.reacted))
    separator = "、" if lang == "ja" else ", "
    return "- " + separator.join((fact, *details))


def render_observation_block(items: tuple[ObservationItem, ...], locale: str) -> str | None:
    """관찰 SYSTEM 블록 본문. 렌더할 항목이 없으면 None — 그때 wire는 지금과 같다."""

    if not items:
        return None
    vocabulary = observation_vocabulary()
    lang = _locale(locale)
    lines = [
        vocabulary["render_templates"]["block_header"][lang],
        vocabulary["guidance"][lang],
    ]
    lines.extend(
        render_observation_line(item, lang) for item in items[: MAX_BLOCK_LINES - _PREAMBLE_LINES]
    )
    return "\n".join(lines)


__all__ = [
    "MAX_BLOCK_LINES",
    "ObservationItem",
    "is_observation_block",
    "observation_block_headers",
    "observation_vocabulary",
    "parse_turn_observation",
    "render_observation_block",
    "render_observation_line",
]
