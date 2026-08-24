import json
from pathlib import Path

ROOT = Path("/Users/johnhuh619/projects/relationship-quest-chat")
DATA = ROOT / "data"

def rw(rel, mutate):
    p = DATA / rel
    d = json.loads(p.read_text(encoding="utf-8"))
    mutate(d)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("re-authored", rel)

# ---- ch1: 중고 서점 북카페 첫 만남 (해원의 영역) ----
def ch1_asset(d):
    d["sceneFacts"] = [
        "장면은 심야까지 여는 중고 서점 한쪽의 북카페 테이블이다. 서가와 테이블을 벗어나는 장소 이동, 행동 지문, 영상 연출을 만들지 않는다.",
        "해원은 야간 근무가 없는 쉬는 날 저녁, 교환할 중고 만화책 몇 권을 들고 들른 참이다.",
        "첫 만남에서 사용자가 명시적으로 신청하기 전에는 캐릭터가 먼저 다음 만남이나 함께 볼 공연을 제안하지 않는다.",
    ]
rw("chapters/moon-first-meeting-cafe-context-v1.json", ch1_asset)

def ch1_def(d):
    d["display"]["title"] = "북카페 첫 만남"
    d["display"]["goalSummary"] = "뮤지컬 취향을 나눈 뒤 애프터를 신청해 수락받는다"
    d["scene"]["sceneKey"] = "BOOK_CAFE_FIRST_MEETING"
    d["scene"]["meetingContexts"] = {
        "ARRANGED_INTRODUCTION": "두 사람은 소개를 통해 이 중고 서점 북카페에서 처음 만나기로 약속했다. 서로의 이름은 알고 있지만, 상대의 성격이나 사생활을 이미 안다고 가정하지 않는다.",
        "CHANCE_ENCOUNTER": "두 사람은 이 중고 서점 북카페에서 우연히 처음 대화를 시작했다. 사용자가 직접 말하지 않은 이름, 약속, 공통 지인이나 사전 정보를 만들어 내지 않는다.",
    }
rw("chapter_definitions/moon-first-meeting-cafe-v1.json", ch1_def)

def ch1_bundle(d):
    c = d["dialogue"]["contract"]
    c = c.replace(
        "- 현재 단계는 첫 만남이고 장소는 고정되어 있다. 장소 이동이나 행동 지문을 쓰지 않는다.",
        "- 현재 단계는 첫 만남이고 장면은 중고 서점 안 북카페로 고정이다. 장소 이동이나 행동 지문을 쓰지 않는다.",
    )
    d["dialogue"]["contract"] = c
rw("split_prompt_bundles/moon-first-meeting-cafe-r1.json", ch1_bundle)

# ---- ch2: 뮤지컬 공연장 (활동 enum 고정) — 후보 작품을 해원 소재로 저작 ----
def ch2_asset(d):
    d["relationshipCanon"] = [
        "두 사람은 중고 서점 북카페에서 처음 만나 대화가 잘 통했고, 함께 뮤지컬을 보기로 약속했다.",
        "오늘이 그 첫 데이트이며, 관계는 서로의 호감을 탐색하는 지인 단계다.",
    ]
    d["activityCandidates"] = [
        {
            "candidateId": "margin-doodles",
            "title": "여백의 낙서",
            "canon": "헌책 여백에 남은 낙서와 밑줄로 책의 전 주인들을 상상해 가는 창작 뮤지컬. 장난스러운 상상과 헌책이 품은 쓸쓸한 여운이 감상 포인트.",
            "isDefault": True,
        },
        {
            "candidateId": "three-am-waiting-room",
            "title": "새벽 세 시",
            "canon": "밤에 일하는 사람들이 한 병원 대기실에서 하룻밤 동안 스쳐 가는 군상극 뮤지컬. 잔잔한 넘버와 조금씩 겹쳐지는 사연이 감상 포인트.",
            "isDefault": False,
        },
    ]
rw("chapters/moon-first-date-musical-context-v1.json", ch2_asset)

# ---- ch3: 심야 매운 국숫집 야장 (해원 canon: 매운 국수, 향 별명) ----
def ch3_asset(d):
    d["sceneFacts"] = [
        "장면은 심야 매운 국숫집 앞 야외 테이블, 이른바 야장이다. 플라스틱 의자와 스트링 라이트, 밤공기와 매운 국물 냄새가 있다. 야장을 벗어나는 장소 이동, 행동 지문, 영상 연출을 만들지 않는다.",
        "테이블에는 맵기가 다른 국수 두 그릇과 소주 한 병, 따뜻한 어묵 국물이 있다.",
        "캐릭터는 술을 마시되 취기 표현은 볼이 조금 따뜻해지거나 말이 조금 느려진 수준을 넘지 않는다. 과음이나 취한 척을 미화하지 않고 상대에게 술을 권하지 않는다.",
        "술은 진솔함의 매개일 뿐 판단력 상실의 장치가 아니다. 취기를 핑계로 말을 흘리거나 책임을 미루지 않는다.",
    ]
    d["relationshipCanon"] = [
        "두 사람은 첫 데이트로 뮤지컬을 함께 봤고, 그 뒤로 서로에게 호감이 있다는 것을 확인해 가는 중이다.",
        "아직 연인은 아닌 썸 단계이며, 말투는 존댓말에 반말이 조금씩 섞이기 시작했다.",
    ]
rw("chapters/moon-some-date-yajang-context-v1.json", ch3_asset)

def ch3_def(d):
    d["display"]["title"] = "심야 국숫집 야장"
    d["scene"]["sceneKey"] = "NOODLE_YAJANG_SOME_DATE"
rw("chapter_definitions/moon-some-date-yajang-v1.json", ch3_def)

def ch3_bundle(d):
    c = d["dialogue"]["contract"]
    c = c.replace(
        "- 현재 챕터는 썸 단계의 술자리이고 장면은 가게 앞 야외 테이블(야장)로 고정이다. 장소 이동이나 행동 지문을 쓰지 않는다.",
        "- 현재 챕터는 썸 단계의 술자리이고 장면은 심야 매운 국숫집 앞 야외 테이블(야장)로 고정이다. 장소 이동이나 행동 지문을 쓰지 않는다.",
    )
    d["dialogue"]["contract"] = c
rw("split_prompt_bundles/moon-some-date-yajang-r1.json", ch3_bundle)

print("done")
