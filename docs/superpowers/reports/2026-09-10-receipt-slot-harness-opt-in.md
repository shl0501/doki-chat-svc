# Reserved receipt slot: harness opt-in

The fleet_load CLI accepts `--reserve-receipt-slot`. Its profile field
`reserve_receipt_slot` is explicitly false by default and is retained in the
existing output manifest profile and runtime PROFILE. API_ENV explicitly exports
CHAT_RECEIPT_RESERVED_SLOT_ENABLED=true/false. The child installer first resets
that variable to false, including older configs lacking the override, so an ambient
shell flag cannot silently activate the experiment.

Only the API experiment selector differs. Chat/API allocation dictionaries, role
counts, offered workload and the normal1000 1,200-second driver deadline remain
unchanged. Enabled API behavior requires the separately reviewed reserved-slot
implementation; this harness change does not implement or enable it by default.

Focused tests exercise CLI default/opt-in, profile equality, unchanged allocation
budgets/deadline, true/false/missing child overrides against ambient true, and
ordinary API environment allowlist rejection. No live trial was performed and no
performance benefit is inferred.
