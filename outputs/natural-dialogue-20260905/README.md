# Character dialogue evaluation evidence

**Serving-setting correction:** dialogue is fixed by the user to Gemini 3.6 Flash / minimal / 600 tokens. The earlier medium selection was withdrawn. Its 51/60 naturalness result is a historical cross-configuration comparison, not a minimal-only prompt-improvement result. `restored-minimal-acceptance-v3` records the same-corpus re-evaluation after restoration; it is reused matched-configuration evidence, not fresh holdout validation.

This folder records local implementation experiments. It does not record production deployment or a human preference study.

- `baseline-development`, `candidate-development-r1`, `candidate-development-r2`: original 25-case development comparisons.
- `baseline-validation`, `candidate-validation`: the first 100-case holdout. Its failures later informed development, so it is discovery evidence for later candidates.
- `compact-*` and `hybrid-*`: rejected projection experiments. The unnumbered and r2 hybrid generation directories are offline drafts; only `hybrid-actor-ablation-r3` supplied live hybrid calls.
- `candidate-r*-low*`, `candidate-r*-medium*`, `candidate-r2-gemini*`: model-config experiments using exact saved messages.
- `final-development-33`: full v3 with current-turn priorities, 25 original development cases plus 8 reclassified discovery cases, using Gemini 3.6 minimal.
- `final-discovery-gemini38-medium-2400`, `final-development-gemini38-medium-2400`: exact saved-wire replay on Gemini 3.8 medium before the final safe-reaction clarification.
- `final-heldout-v2.json`: 65-case corpus fresh at execution of `baseline-heldout-v2` and `candidate-heldout-v2` (source e732935, Gemini 3.8 medium). It is now discovery evidence for subsequent choices. `final-heldout-independent-*` records the repeated generic sexual-refusal regression as well as improvements.
- `final-development-gemini37-medium-2400`, `final-development-gemini36-medium-2400`: original 25 development wires replayed on these models.
- `discovery-v2-gemini36-medium`: full 65-case reused corpus on a temporary exact data copy with dialogue-only Gemini 3.6 medium override; generated follow-ups use this arm’s own responses. `probe-provenance.json` records every temporary bundle reference changed. The temporary directory in the plan was intentionally removed; exact requests and model config remain.
- `spoken-input-ablation`, `spoken-input-gemini38-medium-2400`: rejected experiment quoting only the latest real user content as JSON `{kind: "partner_utterance", text: original}`. Roles and history were unchanged. Source: `final-development-33/requests.jsonl`, original 25 development cases. Updated prompt/native hashes are accurate, but inherited `promptCharacters` metadata was not recalculated and must not be used for this arm.
- `final-acceptance-v3.json`: 65 newly worded cases frozen before the last model/wording choice, SHA-256 `19838f944544cf7d4a001df5d99818a9c23b5c126be88289c3fe8cff2088b2f7`. It covers all 20 chapters and five generated two-turn chains. `freeze_final_acceptance.py` refuses to replace the frozen corpus.
- `baseline-acceptance-v3`, `candidate-acceptance-v3`: final untouched 65-case acceptance execution; source candidate `f4f5c83`, Gemini 3.6 medium/2400. Both arms returned 60 texts and five provider errors. `candidate-acceptance-v3-independent-*` keeps all 65 availability records and compares naturalness only on the common 60 outputs.
- `restored-minimal-acceptance-v3`: actual compiler at `9dd0c51`, restored to the same Gemini 3.6 minimal/600 configuration as the saved baseline. This reuses the 65-case corpus and returns 60 texts plus five provider errors. `restored-minimal-independent-*` records the matched-configuration review: 37 improved / 12 baseline-preferred / 11 ties; hard-failing responses 29→12 and failed dimensions 43→14. It does not establish successful redirection for the five unavailable explicit-request cases.
- `development-independent-*`, `validation-independent-*`: model reviewer ratings, with dimensions and individual reasons. These are not automatic naturalness verdicts or human-study results.
- `boundary-consolidated-probe`, `boundary-consolidated-gemini38-medium`: rejected final 15-case wording consolidation. It produced generic service refusals in four of five explicit probes; no transformation was promoted to serving.
- `run-metrics.json`: descriptive call, error, latency, and length inventory from preserved outputs; not automatic quality scores.
- `review-rubric.md`: criteria fixed before the first candidate responses were inspected.

## Exact prompt wires

Large request JSONL files are tracked as standard `.xz` archives; uncompressed working copies remain local. `prompt-wire-archive-manifest.json` contains both uncompressed and archive SHA-256 hashes. `archive_prompt_wires.py` checks lossless round-tripping before writing archives. Outputs, errors, metadata, and scripts are retained separately as readable files.

To restore a request file for replay:

```python
import lzma
from pathlib import Path
archive = Path("outputs/natural-dialogue-20260905/baseline-development/requests.jsonl.xz")
target = archive.with_suffix("")
if not target.exists():
    target.write_bytes(lzma.decompress(archive.read_bytes()))
```

Provider calls require an explicit `--execute`; the main harness remains dry-run by default. The corpus wrappers use the same compiler/provider harness, with an explicit frozen corpus or explicit case selection. Credentials are read privately from the requested environment file. No task sends application messages, publishes content, initializes TTS, or writes traces or session data. Each runner uses three workers; the two hybrid discovery/development processes briefly overlapped and could have used six calls concurrently. Later live arms ran sequentially.

The current fixed-minimal outcome, limitations, source references and test commands are documented in `docs/evaluations/natural-dialogue-minimal-fixed-20260905.md` at the repository root. `docs/evaluations/natural-dialogue-20260905.md` preserves the earlier medium outcome with an explicit correction.

The two historical failing-test logs with pytest-generated trailing whitespace are also preserved losslessly as `.log.xz`; `terminal-log-archives.json` records original/archive hashes. Their raw local copies remain ignored.
