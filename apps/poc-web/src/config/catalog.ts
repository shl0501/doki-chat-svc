import type { ChapterId, CharacterId } from "../types/api";

export const CHARACTERS = [
  {
    id: "han-seoyun" as CharacterId,
    name: "한서윤",
    tagline: "뮤지컬을 좋아하는 북 디자이너",
  },
  {
    id: "wang-dagyeong" as CharacterId,
    name: "왕다경",
    tagline: "겁 없고 직설적인 객실 방역원",
  },
];

export const CHAPTER_ORDER: ChapterId[] = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_YAJANG",
];

export const CHAPTERS = [
  {
    id: "FIRST_MEETING_CAFE" as ChapterId,
    number: 1,
    title: "카페 첫 만남",
    goal: "뮤지컬 애프터 제안 성사",
    turnLimit: 15,
    entryStage: "STRANGER",
    kernelReady: true,
  },
  {
    id: "FIRST_DATE_MUSICAL" as ChapterId,
    number: 2,
    title: "뮤지컬 첫 데이트",
    goal: "상호 호감 확인",
    turnLimit: 15,
    entryStage: "ACQUAINTANCE",
    kernelReady: true,
  },
  {
    id: "SOME_DATE_YAJANG" as ChapterId,
    number: 3,
    title: "야장 술자리",
    goal: "고백으로 연인 관계를 확정",
    turnLimit: 15,
    entryStage: "FLIRTING",
    kernelReady: true,
  },
];
