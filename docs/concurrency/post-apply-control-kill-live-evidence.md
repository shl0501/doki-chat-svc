# Control SIGKILL after API apply commit: live evidence

**PASS for this bounded correctness scenario.** Root's process exited zero, the fixture passed its fault and final audits, and owned cleanup exited all processes, archived PostgreSQL successfully, and removed its container. This independent review read completed files only; it did not issue database queries or start workloads.

Actual clean sources were Chat `1bcd6ea5a5071535e5d68872c3f7a3f494ebd647` and API `e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2`. Raw artifacts remain at `/private/tmp/rqc-control-after-apply-live-20260910`; the accompanying JSON anchors the manifest, proof files, report, cleanup, and archive by SHA-256 without publishing payloads or operation identities.

The exact target control process reported APPLIED, and the fixture's independent PostgreSQL read observed the committed APPLIED receipt with ACK pending, matching live source claim, original identity, one canonical dialogue, and two history rows. This was after local commit and before source ACK; an HTTP fast-path duplicate could not satisfy the control APPLIED prerequisite.

The retained control generation1 Popen received SIGKILL and exited -9. Its source claim was still live at the signal. The unchanged 120-second lease expired naturally before generation2 became ready. Replacement readiness was 121.285 seconds after the signal and 1.355 seconds after the recorded deadline. The replacement PID produced the exact same event/digest DUPLICATE observation. Final proof requires unchanged turn/history/canonical effects and the exact receipt ACK plus tombstone. The immutable GET replay proof and original terminal identity also passed.

Final audits passed for 16 unique expected operations across eight calls, with no unlisted scoped message jobs; eight final history pages contained 56 items; inventory was complete. The 240-second scenario budget was unchanged.

This is one interrupted target among eight initialized calls; remaining messages execute after recovery. It is not residual availability, N-1 capacity, or performance evidence. The final live control snapshot contains periodic work (one active control operation and checked-out connection), so this report does not assert every live gauge was simultaneously zero. Process exit is established separately by cleanup. The database-outage and unknown-ACK-commit scenarios are separate gates.
