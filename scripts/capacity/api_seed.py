from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import select

from scripts.capacity import api_server

DEFAULT_CHARACTER_ID = 860001
DEFAULT_CHARACTER_UID = uuid.UUID("c6fca6ba-406f-4ec2-a3dd-9677f7215dfe")
DEFAULT_STAGE_UIDS = {
    1: uuid.UUID("74d2ca6b-83b0-4cc4-94c2-5d61e0962166"),
    2: uuid.UUID("4b0be885-922a-406c-9f66-31a048155c93"),
    3: uuid.UUID("d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5"),
    4: uuid.UUID("0a7c5ad6-a7a4-42aa-b1a7-f582ee0d6afa"),
}
ENTRY_STAGES = {
    1: "STRANGER",
    2: "ACQUAINTANCE",
    3: "FLIRTING",
    4: "DATING",
}
CLIP_KEYS = ("smile", "giggle")


async def seed(args: argparse.Namespace) -> dict:
    api_server.prepare_environment()

    import app.models  # noqa: F401
    from app.db.session import AsyncSessionLocal
    from app.models.character.character import Character
    from app.models.character.character_stage import CharacterStage
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.member.member import Member
    from app.models.member.member_character import MemberCharacter
    from app.services.character import clip as clip_service

    now = datetime.now(UTC)
    member_ids = list(range(args.start_member_id, args.start_member_id + args.members))
    async with AsyncSessionLocal() as db:
        character = await db.scalar(select(Character).where(Character.id == args.character_id))
        if character is None:
            by_uid = await db.scalar(
                select(Character).where(Character.character_uid == DEFAULT_CHARACTER_UID)
            )
            if by_uid is not None:
                raise RuntimeError("coordinated character UID already belongs to another id")
            character = Character(id=args.character_id, character_uid=DEFAULT_CHARACTER_UID)
            db.add(character)

        character.name = "Lee Seoyeon"
        character.handle = args.handle
        character.gender = "female"
        character.age = "25"
        character.description = (
            "Capacity test character backed by the local chat-svc content publish."
        )
        character.job = "Keyboardist"
        character.hobby = "Late cafe rehearsals"
        character.likes = "Warm conversation"
        character.tmi = "Test-only seed row"
        character.call_enabled = True
        character.chat_enabled = True
        character.is_active = True
        character.voice_id = None
        await db.flush()

        for stage_no, stage_uid in DEFAULT_STAGE_UIDS.items():
            stage = await db.scalar(
                select(CharacterStage).where(
                    CharacterStage.character_id == character.id,
                    CharacterStage.stage_no == stage_no,
                )
            )
            if stage is None:
                stage = CharacterStage(character_id=character.id, stage_no=stage_no)
                db.add(stage)
            stage.stage_uid = stage_uid
            stage.mode = "FREE_CHAT" if stage_no == 4 else "MISSION"
            stage.entry_relationship_stage = ENTRY_STAGES[stage_no]
            stage.display_name = f"Capacity stage {stage_no}"
            stage.title = f"Capacity stage {stage_no}"
            stage.goal = "Keep the local capacity path deterministic."
            stage.turn_limit = None if stage_no == 4 else 10
            stage.stage_slug = f"capacity-stage-{stage_no}"
            stage.chat_content_revision = f"capacity-seoyeon-stage-{stage_no}-v1"
            stage.synced_at = now

        await db.flush()
        for sort_order, clip_key in enumerate(CLIP_KEYS, start=1):
            await clip_service.register_clip(
                db,
                character_id=character.id,
                clip_key=clip_key,
                key=f"api-svc/capacity-local/characters/{character.id}/clips/{clip_key}/original.mp4",
                size=1,
                is_video=True,
                stage=1,
                title=f"Capacity {clip_key}",
                description="Local fake clip for capacity followup selection.",
                mood="good",
                status="live",
                source="capacity-local",
                slots=[
                    {
                        "play_type": "followup",
                        "sort_order": sort_order,
                        "is_active": True,
                    }
                ],
                triggers=[clip_key],
            )

        created_members = 0
        created_pairs = 0
        created_rooms = 0
        for member_id in member_ids:
            member = await db.get(Member, member_id)
            if member is None:
                created_members += 1
                member = Member(id=member_id)
                db.add(member)
            member.nickname = f"capacity-u-{member_id - args.start_member_id + 1:03d}"
            member.status = "active"
            member.email = f"capacity-u-{member_id}@capacity.local"

            pair = await db.scalar(
                select(MemberCharacter).where(
                    MemberCharacter.member_id == member_id,
                    MemberCharacter.character_id == character.id,
                )
            )
            if pair is None:
                created_pairs += 1
                pair = MemberCharacter(member_id=member_id, character_id=character.id)
                db.add(pair)
                await db.flush()
            pair.cleared_stage_count = 0
            pair.affinity_base = None

            if args.rooms:
                room = await db.scalar(
                    select(ChattingRoom).where(
                        ChattingRoom.member_id == member_id,
                        ChattingRoom.character_id == character.id,
                    )
                )
                if room is None:
                    created_rooms += 1
                    db.add(
                        ChattingRoom(
                            member_character_id=pair.id,
                            member_id=member_id,
                            character_id=character.id,
                        )
                    )

        await db.commit()

    summary = {
        "character": {
            "id": args.character_id,
            "handle": args.handle,
            "character_uid": str(DEFAULT_CHARACTER_UID),
            "coordinated_stage_uid": str(DEFAULT_STAGE_UIDS[1]),
            "stage_uids": {str(k): str(v) for k, v in DEFAULT_STAGE_UIDS.items()},
        },
        "members": {
            "count": len(member_ids),
            "first_id": member_ids[0],
            "last_id": member_ids[-1],
            "created": created_members,
        },
        "pairs_created": created_pairs,
        "rooms_created": created_rooms,
        "stage_rows": len(DEFAULT_STAGE_UIDS),
        "clip": {"clip_keys": list(CLIP_KEYS), "status": "live", "stage": 1},
    }
    if args.format == "load":
        from app.services.auth import create_access_token

        return {
            "character_id": args.character_id,
            "members": [
                {"member_id": member_id, "token": create_access_token(member_id)}
                for member_id in member_ids
            ],
        }
    return summary


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Seed API disposable DB for local capacity tests.")
    p.add_argument("--members", type=int, default=300)
    p.add_argument("--start-member-id", type=int, default=100001)
    p.add_argument("--character-id", type=int, default=DEFAULT_CHARACTER_ID)
    p.add_argument("--handle", default="capacity_seoyeon")
    p.add_argument("--no-rooms", action="store_false", dest="rooms")
    p.add_argument("--format", choices=("summary", "load"), default="summary")
    p.add_argument("--output", type=str, default="")
    p.set_defaults(rooms=True)
    return p


def main() -> int:
    args = parser().parse_args()
    if args.members < 1:
        raise SystemExit("--members must be positive")
    result = asyncio.run(seed(args))
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        from pathlib import Path

        output = Path(args.output)
        output.write_text(payload)
        output.chmod(0o600)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
