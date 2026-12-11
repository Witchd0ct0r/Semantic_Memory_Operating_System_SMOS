# Block references, missing documents and obligations — verification record (2026-12-11)

Design `docs/superpowers/specs/2026-12-11-references-missing-documents-obligations-design.md`, plan
`docs/superpowers/plans/2026-12-11-references-missing-documents-obligations.md`. Suite: **1307 passed** (1284 before this project).

## Real server

Script `docs/runbooks/scripts/e2e_refs_missing_obligations.py` (store seeded with the current code, turned into a schema-6 store by dropping
`block_refs` and resetting the version, then migrated; bundled embedding model, no network; the server is always stopped and no listener remained).
Result: **22/22 checks passed**.

| Area | Checks |
|---|---|
| Upgrade 6 to 7 | A copy of the schema-6 store opens as version 7 in about 0.01 s with the `block_refs` table (eight columns) and `metadata.db.bak-v6`; the server then starts on the schema-6 store and migrates it. |
| References | `5.2` resolves to block 2; `Annex D` is ambiguous between clauses `D` and `d.` (blocks 3 and 4); `Table 9` is unresolved; `referenced_by` lists the citing block on each target; a re-send with unchanged text and no `refs` keeps the segments and empties every list; the old document reads empty lists without error. |
| Obligations | English and German found in block order (`must`, `shall`, `darf nicht`, `muss`), none from the figure description; every sentence equals `block_text[char_start:char_end]`; the sentence containing "e. g." is whole; `role=normative` drops the example block; paging keeps the total. |
| Missing documents | `ISO-1` (cited twice) and `ISO-2` listed, most cited first, with the link's clause; `tag=norm:RF` counts only that norm's citations; after ingesting `ISO-1` it disappears. |
| Auth | Read-only tokens read all three; no token is 401 on both new routes. |

## Findings during the work

- `tests/test_backup_load.py::test_loading_pre_0_5_backup_migrates_and_scopes` simulates an old backup by dropping the tables that did not exist then; it did not
  drop `block_refs`, so migration 7 found the table already present. The simulation now drops it too (a real old backup never has it).
- `tests/test_missing_documents.py` passed alone and failed in the full run: other tests reset the adapter registry, and `cites` is an edge type only while the
  requirements adapter is registered. The file now registers it in an autouse fixture.

## Review (inline)

Whole-branch self-read: no further defect found. Notes: `list_missing_documents` reads every document node and the edges of each placeholder per request
(fine for a store of thousands of documents, not measured at larger sizes); `find_obligations` rebuilds the document text once per request through `read_blocks`;
"ist zu" / "sind zu" also occur in the sense "too" and can give false positives (documented).

## Not verified

- Behaviour on a large real corpus (no company data in the repo); latency of `missing-documents` and `obligations` on a large store.
- Reference quality depends entirely on the parser giving blocks clauses and sending `refs`; the parser brief is untested against the real parser.
