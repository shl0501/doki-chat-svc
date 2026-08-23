# Task 1 Report: Evidence Model and Persona Information Architecture

## Status

Complete. Task 1 was implemented in the supplied isolated worktree on branch
`codex/persona-writer-standard-v1`.

## Commit

- `cc757e2 docs: define persona writer evidence architecture`
- The commit contains only
  `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`.

## Implemented scope

- Added the required title, date, status, applicability boundary, authority
  statement, four evidence labels, and explicit paper-to-project claim boundary.
- Added one research-to-rule table with the nine approved primary sources,
  publication status, direct finding, bounded project use, and claims explicitly
  not made.
- Limited GEPA to optional offline candidate-generation inspiration and did not
  present it as persona-quality evidence or a runtime optimizer.
- Defined the six required information layers: Character Core, Behavior Loops,
  Expression Grammar, Relationship Delta, Scene State, and History Evidence.
- Added all four required subsections to every layer: `소유 정보`, `넣지 않을 정보`,
  `Writer 주입 원칙`, and `검토 질문`.
- Added the unfilled Character Core, Expression Grammar, and Relationship Delta
  conceptual authoring templates and preserved current schema/template ownership
  of exact JSON keys.

## Source-of-truth review

The implementation preserves the inspected ownership boundaries:

- PersonaSpecV5 owns stable psychology, expression, life material, and the loop
  catalog.
- Relationship Profile owns current-stage ceilings, deltas, and enabled loop
  references.
- Chapter/engine owns scene facts, beat, outcome, and terminal act.
- Code and existing guides remain contract authority; the new document is an
  internal recommendation standard.

## Validation

The Task 1 commands were run exactly:

```bash
rg -n '^#|\[연구 근거\]|\[제품 권고\]|\[내부 관측\]|\[검증 필요\]' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
rg -n 'Character Core|Behavior Loops|Expression Grammar|Relationship Delta|Scene State|History Evidence|STAYS|CHANGES|NOT YET' docs/character-authoring/research-grounded-persona-writer-standard-v1.md
git diff --check -- docs/character-authoring/research-grounded-persona-writer-standard-v1.md
```

Results:

- All four evidence labels were found.
- All six information layers and `STAYS`, `CHANGES`, `NOT YET` were found.
- `git diff --check` produced no output.

Additional structural checks confirmed six layer headings, six occurrences of
each required subsection, nine approved source rows, the complete claim boundary,
and all required template fields. The staged and committed path checks confirmed
that the commit contains exactly one file: the named standard file.

## Self-review

Reviewed the complete staged 255-line diff against every Task 1 requirement.
No missing required section, extra research source, filled sample dialogue,
runtime topology change, schema authority claim, or GEPA overclaim was found.

## Concerns

None.

## Publication-status review fix round

- Corrected `LLMs Get Lost in Multi-Turn Conversation` from a 2025 preprint
  label and arXiv citation to an ICLR 2026 peer-reviewed conference-paper label
  and the official ICLR proceedings citation.
- Corrected `GEPA` from a 2025 preprint label and arXiv citation to an ICLR 2026
  peer-reviewed conference-paper label and the official ICLR proceedings
  citation.
- Preserved both rows' direct findings and bounded project-use language without
  alteration. GEPA remains optional offline candidate-generation inspiration,
  not persona-quality evidence or a runtime optimizer.
- Target-document fix commit: `44ab30e docs: correct ICLR publication status`.
- Re-ran all three Task 1 validation commands successfully. Both the target-only
  and repository-wide `git diff --check` completed with no output.
- Confirmed the fix commit contains exactly
  `docs/character-authoring/research-grounded-persona-writer-standard-v1.md`.
