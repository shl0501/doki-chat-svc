# Natural character dialogue: implementation contract

- 날짜: 2026-09-05
- 상태: 구현 완료, 현행(`writerRegister=v3`; 2026-09-07 인덱스 감사).

The user has explicitly requested actual product-quality improvement, not another proposal. This implements the previously discussed actor identity, scene grounding and persona cleanup with the user's newer requirement to avoid fixed dialogue exemplars. User-facing Korean should sound like spontaneous speech.

## Required behavior

- Preserve one in-world speaking character through ordinary, confusing, author/assistant-switch, insulting, hateful and sexual-boundary inputs.
- Preserve persona-specific idiolect separately from chapter-specific honorific register.
- Produce spoken Korean, with context-dependent short responses and natural variation; no minimum-length padding, canned three-part response formula, forced question, narrator, or customer-support refusal.
- Treat ordinary profanity according to intent and target, without automatically moralizing. Respond to insults as the character without escalating threats or endorsing protected-group hatred.
- Allow non-graphic adult romance and flirting at the established relationship stage. Redirect explicit sexual requests in the character's voice, without sexual acts/anatomy narration or service-policy explanations. Preserve consent and adult-only romantic context.
- Established scene facts exist even when history is empty. Do not invent the user's prior speech, actions, choices, feelings, clothing, or exact drink. Actual user self-corrections remain valid.
- No fixed output dialogue examples in the serving prompt. Use expressive and behavioral rules, and evaluate repetition across contexts.
- Preserve character flaws and agency; all characters must not converge on a warm, ideal helper.

## Architecture

Add an opt-in `writerRegister=v3` for new immutable active bundles. Preserve legacy v1/v2 compilation for pinned sessions. v3 has an actor-facing system contract and meaningful persona projection, with no synthetic author acceptance conversation. Serving records should contain actual conversation turns only; archives are clearly bounded evidence. Model/provider normalization must retain the intended boundaries.

New content revisions repair the active five-character, twenty-chapter pack: causal/voice prose, opening/register/scene conflicts, duplicate length constraints and copied rules. Old revision files remain unchanged. New quest revisions in the local ACTIVE manifest point to a closed, valid new content graph only after compilation and evaluation succeed.

Keep the existing streaming/TTS and assessment topology. Do not add a runtime semantic judge, hidden second draft call, or generic-assistant fallback to hide failures. The user-fixed dialogue configuration is Gemini 3.6 Flash / minimal / 600 maximum output tokens, using the existing dialogue-gemini-3-6-flash-native-minimal-v1 revision. Improve prompts/content under this fixed configuration; comparative experiments do not authorize changing it. Product deployment is distinct from a verified local candidate.

## Evidence and acceptance

Use existing local research standard and verified primary papers (Dynamic Persona Coherence, ACL 2026; PersonaForge, Findings ACL 2026; Persistent Personas, EACL 2026) as bounded inspiration, not proof that a schema or prompt is effective. The failed Final Character Brief experiment and the current exploratory 88 calls demonstrate that adding rules alone is insufficient.

Compare actual original and candidate model outputs on a frozen corpus. Score speaker identity, register, scene/user-fact grounding, idiolect, spoken naturalness, response relevance, abusive-input handling, non-graphic romance and repetition separately. Preserve raw outputs and model/prompt hashes. Use a small development subset first, then disjoint wording and multi-turn checks on all five characters and all twenty chapters. Do not report a few passing probes as universal quality.

Deliver tested code/content plus reproducible evidence and remaining limits. Preserve unrelated user changes in the main checkout.
