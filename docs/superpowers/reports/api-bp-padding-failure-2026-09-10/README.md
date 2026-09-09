# Valid padded no-read: real blocking, socket closure FAIL

Frozen Chat2ff1ce03/API9a50d3f. This is an explicitly padded wire fault, not normal-payload capacity. Valid500-character dialogue committed exactly once (READY/event4/turn1/hash match), its lease released, the provider completed once, Chat/API permits and product relay bytes drained, and the ASGI request finished while the client remained held.

Real pressure occurred: pause17/resume16, maxbuffer4474,15 sends entered the same paused flow, longest correlated wait5001ms,2 cancelled sends. The harness added323584 comment bytes across79 complete-boundary bodies, below4MiB. Instrumentation retained bytes returned to0, peak4277.

The case is FAIL because connection_lost remained false at45s. The pre-fix transport_is_closing field updated only on connection_lost, so its false value does not establish that close() had not begun; the missing connection_lost still establishes the required closure proof was absent. The following instrumentation correction samples is_closing live from one bounded selected-transport reference and releases that reference on connection_lost. No abort is injected.

API logs show the final empty ASGI body waiting through the product send timeout. Runtime cleanup subsequently exited every owned process, archived successfully, and removed the container. Trickle is held pending the API transport correction. Original JSON is preserved losslessly in gzip files with decompressed hashes.
