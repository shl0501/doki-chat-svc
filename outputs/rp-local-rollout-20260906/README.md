# Local RP compiler and content rollout — 2026-09-06

The user authorized applying the pushed RP improvements. The incident and active
test application were local; rollout targeted `dokilabs-clean` at
`http://localhost:5173`. No cloud/production deployment or main-branch merge was
performed. The separate `dokilabs-ordered-test` stack was not changed.

## Applied state

- Source: `2e724ace5b4e1312b471f3c9a5f82482b74b4194` on `codex/rp-natural-dialogue`.
  This adds two PostgreSQL test-fixture corrections to the reviewed RP source;
  runtime source and content remain identical to `ad9f442`.
- Image: `relationship-quest-chat:rp-2e724ac`;
  `sha256:65e771ee1c738ff56fcdf575537aaac47194938d3b359e9f5ea4e9e344a2e7c4`.
- Local chat API, assessment worker, and turn-result-delivery worker all run this
  image and are healthy. The existing Compose terminal-worker service key is
  retained with the current `relationship-quest-turn-result-delivery-worker` command.
- Applied existing migration `0002_free_chat` → `0003_ordered_terminal_delivery`.
- Published release: `release-e5f58e19867e4a1c89ab3678fceeaa7a`.
  Publish created 45 versions for five characters and 20 chapters; verify drift is zero.
- All 20 current chapter bundles resolve to `writerRegister=v3`, frame
  `split-frame-r5-v13`, Gemini 3.6 Flash native minimal, and 600 output tokens.
- API catalog synchronization updated the 15 existing chapter rows and added the
  five authored free-chat chapter UIDs. All five characters now satisfy the deployed
  API's `is_chat_ready` contract. Character metadata, existing chapter UIDs, user
  progression, other characters, and the deployed API image were preserved.

## Verification

- Ordinary gate: Ruff, 43 canaries plus 2,852 tests passed; 293 skipped and two
  pre-existing warnings. PostgreSQL was separately executed rather than counted
  among the skips.
- Isolated PostgreSQL gate: 296 passed, zero skips; its temporary database was removed.
  Initial 22 failures were caused by a synthetic historical release being used for
  current-character fixture runs and one stale v9 expectation. Commit `2e724ac`
  keeps separate immutable fixture releases and pins each run to the appropriate one.
  Production pinning behavior was not weakened.
- Image build, configured Compose chat/restart smoke, and restore smoke passed.
  The first Compose attempt had no real Gemini credential and returned
  `PROVIDER_REQUEST_REJECTED`; the configured rerun succeeded. The first final
  ordinary-gate attempt found formatting errors in the new operational script;
  these were corrected before the passing gate.
- Both local databases were backed up privately; a second chat backup was captured
  after draining the three chat processes. No database or volume was reset.
- The chat backup was restored to an isolated PostgreSQL server, migrated, published,
  and verified before rollout. All seven pre-existing run snapshots retained
  fingerprint `b251d605766e64917c7e07d188c268ba`; this fingerprint also matched after
  actual rollout and before the new test run. Their pinned content remains resolvable.
- The pre-existing 25 terminal jobs in non-retryable FAILED state became DEAD under
  the existing migration. They were not retried, deleted, or counted as new failures.
- A fresh test guest sent `안녕 우리 뭐하고 잇었지` through the web proxy's normal
  `/api/v1/conversations/lee-seoyeon/messages:stream` route. HTTP 200 returned
  `accepted`, text/segment events, and `output_ready` in 1,870 ms. The run pinned
  this release, v3/v13, and the minimal/600 model; generation became READY, terminal
  delivery became DONE, and the API ledger became completed. No TTS was requested.
  This proves the deployed route and configuration, not universal response quality.

## Persistence and local operations

Existing open runs keep their original immutable content pins. Newly created runs
use the published release. No existing user run was forcibly closed or repinned.

The machine-local override is
`/Users/johnhuh619/projects/deployments/local/compose.rp-natural-dialogue.yaml`.
Keep it when recreating chat services:

```bash
cd /Users/johnhuh619/projects/deployments/local
docker compose -p dokilabs-clean -f compose.yaml -f compose.rp-natural-dialogue.yaml up -d --no-deps --no-build chat-api chat-worker chat-terminal-delivery-worker
```

The deployments checkout's pre-existing local changes were preserved; the override
is an additional local file. Backups and temporary guest credentials are excluded
from Git under `_workspace/rp-local-rollout-20260906`.

Detailed records: `deployed-content.json`, `catalog-preflight.json`,
`catalog-applied.json`, `web-e2e.json`, `web-e2e-pin.json`, and
`web-e2e-api-ledger.json`. `sync_local_catalog.py` defaults to preflight; applying
requires the exact preflight fingerprint and equality with the deployed catalog.
No frontend fallback policy was changed; the five synchronized characters now take
the valid stream path in the tested deployment.
