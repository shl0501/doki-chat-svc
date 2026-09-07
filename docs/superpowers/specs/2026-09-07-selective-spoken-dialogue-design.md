# Selective spoken dialogue

- 날짜: 2026-09-07
- 상태: 철회됨(발행 당일; 2026-09-07 인덱스 감사) → `docs/evaluations/2026-09-07-single-call-speech-acts.md` — frame v26이 문장 선택 후처리 없이 단일 호출로 복원(커밋 a6a066de). 본문의 'frame v25 → active pointers'는 더 이상 사실이 아니다. 본문은 역사 기록으로 불변. 인덱스는 `README.md`.

The product needs normally 2–3 spoken sentences and a final ceiling of four. The final implementation selects original sentences from long actor drafts. It does not generate replacement wording. This reduces extended explanation while retaining selected vocabulary and speech level exactly. It cannot repair awkward wording already in the draft.

## Actor and selection contract

Keep the actor prompt, all real history, persona, model and reasoning unchanged. Optional frame-v2 `writer.speechEdit` carries a pinned instruction and numerical bounds outside the actor messages. The actor remains Gemini 3.6 Flash native / minimal / 600 output tokens. The selector uses the same client and configuration.

Drafts of at most three counted sentences and 120 characters pass byte-for-byte without another call. Longer drafts are split into numbered original sentences. A structured call receives only the pinned instruction, the current user message, those candidates and any required IDs. Its dynamic `sentence_ids` schema enumerates actual source IDs. Validate plain integers, bounds, unique ascending order, required IDs, 1–4 selected sentences and at most 400 characters. Reconstruct only original sentences in order, joining inter-sentence whitespace with one space.

Required IDs narrowly protect speech-level negotiations (`말 놓기`/`존댓말`/`반말`) and explicit negative imperatives (`-지 마`, `-지는 마`, `-지 마세요`, `-지 말아 줘/주세요`). This is not a general semantic equivalence checker. Missing required IDs or other selection validation errors receive one repair with the rejected payload and machine-readable errors. A second invalid selection raises; it does not leak the long draft or truncate its tail. Provider errors and cancellation propagate without further selection attempts.

The sentence counter is a conservative punctuation/newline heuristic, not Korean morphological analysis. Decimal periods and ellipses are retained as pauses. Both selection and final validation use the same boundaries.

## Delivery and compatibility

For policy-enabled normal chapter dialogue and girlfriend free chat, buffer the actor draft, run selection when eligible, apply existing dialogue/proposal guards, then deliver only the final text to UI, TTS, transcript and assessment. Even short policy-enabled replies wait for completed validation. Authored openings and settlement writers keep their independent contracts. Old frames without this field keep their previous one-call streaming behavior.

Retain actor/selector completions, prompt hashes, payloads and validation results in the generated audit. Buffered provider telemetry sums serial provider durations; this is distinct from full user-visible wall time. The evaluation records actor-plus-selection delivery latency separately. The public reply remains normal dialogue text; the new structured schema is internal.

## Content and evidence

Local opt-in is immutable frame v25 → 20 bundles → 20 chapter definitions → five quests → active pointers. Existing committed revisions remain. No production release, database migration or pinned-run rewrite is part of this local change.

The free-rewriting trial was rejected after broader live tests changed register, apologies, affection and scene details. The unpublished v24 frame and all its dependent trial payloads are archived outside serving data. The final actor wire is byte-identical to v15 across all 65 validation requests. No canned dialogue examples or fabricated actor acceptance history were added.

Final evidence comprises the 65-case live evaluation, targeted production-helper reruns for two newly protected boundaries, actual-helper speech-negotiation success/repair, independent fidelity review, and the real application journey. The three earlier probes with only required ID 5 are exploratory evidence; production protects IDs 5 and 6, and is verified separately. See `outputs/utterance-contract-20260907/README.md` for measured results, rejected trials and remaining limitations.
