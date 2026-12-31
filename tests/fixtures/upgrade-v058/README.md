# OpenSquilla v0.5.8 session database

This synthetic fixture captures a fresh startup of commit
`e41d20356bf41053f5c3f65aa95ca537ccc2d6dc`. It includes all 51 migration IDs,
both V010 entries, and the tables, indexes, triggers and FTS5 virtual table
installed by `SessionStorage.open()`. A database upgraded from v0.5.4 can have
a different column order for `sessions` and `transcript_entries`.

Run `uv run python scripts/build_v058_upgrade_fixture.py` in a checkout containing
that Git object. The builder imports the release sources from a temporary archive,
runs the migrations and opens an empty database. It compares every application
schema definition with a replay and runs SQLite's integrity check. SQLite creates
its own internal tables and FTS shadow tables on replay.

`sessions.delta.sql` contains new and replaced definitions. The release gate
uses `schema_sql_v058()` to combine them with unchanged v0.5.4 definitions and
checks the assembled SQL digest. The manifest stores only the ten additional
migration files and ledger hashes. The fixture omits personal data and wall-clock
values. Audit IDs are deterministic, and the billing start time is set to zero.
The preservation harness adds its own synthetic conversations.
