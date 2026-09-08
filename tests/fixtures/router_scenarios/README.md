# Router regression fixtures

These test-owned snapshots preserve the exhaustive user-message inputs used by the ch2
mutual-interest and ch3 confession router regression tests. They are runtime behavior
fixtures, not active evaluation datasets.

Both files were copied byte-for-byte from `relationship-quest-chat` commit
`2022dbcebf6061b102a608196f6c105a31da0731` before evaluation ownership moved to Backoffice:

- `core-first-date-golden-v0.2.0.jsonl` — SHA-256
  `340c69fe6193bb67914fea6a339771f49db2e49616186502aa23cf384a0a93bb`
- `core-some-date-golden-v0.2.0.jsonl` — SHA-256
  `213436dcb9ef7bdc95ebee4f160e819202cdabef5041c1324829753fa89c5c2f`

The complete datasets remain under Backoffice `eval-svc/data/evaluation/`; these copies exist
only so chat's serving tests do not depend on evaluation-owned paths or packages.
