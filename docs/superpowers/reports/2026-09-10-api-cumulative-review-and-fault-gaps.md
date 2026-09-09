# API cumulative review and remaining fault coverage

Reviewed exact base ca88c211e8e5178c08ef7127916cd337fb073347 through
HEAD e1c483b4441b40ffc0d536e9fa3edea8cdba1ac2, 19 changed app files, against the
concurrency API plan global/A0/A2/A3 constraints. No concrete cross-feature
correctness defect was found in this bounded review. Examined immutable completion
identity/active lease before local-due gating; transaction exit before remote
release; readiness guards and postcommit wake; read-only owned GET replay; actual
ASGI send deadlines and stale-cycle abort fencing; upstream-close-before-lease;
and default-off reserved-slot aggregate accounting. Capacity/deadline failures are
not reclassified by this source verdict.

Independent command, run once in the API worktree with its existing interpreter:

```
PYTHONPATH=. .venv/bin/python -m pytest tests/test_completion_durable_due.py tests/test_completion_wakeup.py tests/test_server_response_abort.py tests/test_stream_middleware_send_lifecycle.py tests/test_receipt_reserved_slot.py tests/test_run_event_consumer.py -q
```

45 passed in2.03s, eight existing SQLite foreign-key DROP warnings. No full suite,
PostgreSQL or live probe was run for this review; no repeat run for this document.

## V1/V2 source coverage map

The verification plan explicitly requires actual PG and independent service
processes for its V2 rows. A source test existing is not a claim it was executed
in this audit or that it covers the whole process-level scenario.

| Scenario | Existing exact source coverage | Remaining boundary |
|---|---|---|
| Flag rollback / downgrade | API tests/test_run_event_rollback_drain.py::test_flag_off_still_discovers_unseen_state_after_every_receipt_acked; Chat tests/test_run_events_postgres.py::test_recovery_flag_off_still_emits_failed_reserved_attempt; tests/test_lifecycle_commands_migration.py::test_downgrade_refuses_unacknowledged_lifecycle_command; API integration/test_run_event_application_postgres.py::test_receipt_migration_roundtrip_and_used_table_downgrade_guard | These do not demonstrate switching an actual running fleet to a specifically identified previous compatible binary while dual-write work drains. |
| DB connection loss | Chat tests/test_inline_connection_loss_postgres.py::test_real_connection_loss_retains_inline_cleanup_until_exact_attempt_is_confirmed uses pg_terminate_backend | Actual independently running process DB interruption at preparation, canonical commit/unknown outcome, and ACK with restored connectivity is not established by that cleanup-connection case. |
| Late lower-ID commit | Chat tests/test_run_events_postgres.py::test_two_claimers_and_late_lower_id_commit_cannot_lose_events | Direct real-PG concurrency proof exists; not a separate multi-service process interruption trial. |
| Poison identity/digest/schema | API tests/test_run_event_application.py::test_wrong_identity_or_unrepresentable_reference_never_applies; ::test_same_event_id_different_valid_digest_cannot_change_effect; ::test_wire_rejects_corrupt_or_noncanonical_receipts | A combined live poison→quarantine→retained source capacity→bounded new admission rejection→repair/drain trial is not demonstrated. |
| Stale ACK/release | Chat tests/test_run_events_postgres.py::test_exact_claim_release_ack_tombstone_and_reservation; tests/test_lifecycle_commands_postgres.py::test_completion_lease_takeover_excludes_stale_ack and ::test_completion_release_is_fenced_from_expired_or_reclaimed_tokens; API tests/test_run_event_consumer.py::test_old_ack_response_cannot_clear_newer_claim | Strong repository/consumer coverage; do not relabel a mock delayed ACK as an actual network partition. |
| Commit/apply process death | scripts/probe_inline_process_loss.py kills an accepted held provider and fences the old attempt; scripts/capacity/replica_fixture.py control-claim-kill and HTTP kill/drain | Existing live records prove their exact barriers. Held-provider kill is not an exact after-canonical-commit-before-response kill; control claim kill is not both sides of the API apply COMMIT boundary. |
| Assessment gaps | Chat tests/test_run_state_delivery_postgres.py::test_raw_assessment_completion_retains_future_state_until_contiguous_projection; tests/test_lifecycle_commands_postgres.py::test_active_generation_cutoff_later_assessment_projection_completes | Direct PG guard coverage exists; preserve exact injection scope. |
| Receipt ACK loss | API tests/test_run_event_consumer.py::test_commit_then_lost_ack_retries_only_ack_and_compacts_payload | Lost-ACK mock demonstrates effect idempotency, not disposable DB outage during ACK. |
| Retention/replay | Chat tests/test_run_events_postgres.py::test_acknowledged_state_replay_does_not_leak_a_reservation; live cross-Chat GET replay; independent archived restore audits | Very-late replay after an actual cold-storage move and compatible-version rollback is separate from immediate replica replay. |

Highest-priority bounded follow-ups: (1) real process/disposable-DB interruption at
commit or ACK with exact unknown-outcome reconciliation; (2) immutable before/after
COMMIT kill barriers covering canonical and API apply; (3) specified compatible
binary rollback with accepted work in flight; (4) integrated poison/backpressure
repair. These are coverage gaps, not inferred product bugs. They require explicit
isolated harnesses and coordinated live windows; none was implemented or run here.

V1 already has fixed-cardinality receipt-phase timing, completion readiness reasons,
per-process protected capacity and request-correlated workload telemetry. Its
remaining evidentiary limits matter: applied_at does not preserve first-claim time,
cleared state payloads do not preserve publication history, and SQL55P03 alone does
not identify its blocker. Preserve bounded phase/process/request evidence during
future faults rather than deriving these facts from final database state.
