# v27 integration with chat-svc main — 2026-09-07

Main `de49e05` includes the opening audio key change (`api-svc/`) and consumes the same chapter/quest
revision names as the independently published v27 branch `bfd1dc4`. The merge preserves every
existing immutable main content file byte-for-byte. The v27 frame and all 20 measured bundles are
also preserved byte-for-byte. Existing bump tooling links those bundles into 20 new chapter
definitions and five new quests, carrying the opening audio keys from main.

The original local-only conflicting chapter/quest payloads remain in `bfd1dc4` history and its
immutable DB release; the merged tree uses main as the canonical owner of their colliding names.
Free-chat v9 definitions are retained; v10 avoids reusing their existing names during the bump.
The original frozen experiment requests and result files are unchanged.

`plan.json` records the exact 25 writes; `integrity.json` independently compares them to main and
the measured v27 leaves. Runtime and deployment code equal main. All 70 frozen D candidate wires
still match. `validation.json` records the full serving and disposable PostgreSQL gates.

The api-svc checkout is on an old authoring branch whose seed has three chapters per character.
UID validation therefore uses its `origin/main` seed, recorded by commit and hash in
`platform-uid-source.json`; all five chat characters and 20 chapter UIDs align. No UID was changed.

This integration prepares a main push. The existing backend workflow tests main, publishes an
image and dispatches a deployment candidate. A Git push is not proof of a completed production
rollout or database publication.

The merged content was subsequently published locally as `release-7eee673dc62d48e1a8075a91f090592f`
from source `410d343`. Verification found zero drift, v27 on all 20 current chapters,
15 correctly prefixed authored opening audio keys, unchanged fingerprints for 15 existing run
snapshots, and HTTP 200 on `/live` and `/ready`. No new model calls were made.
