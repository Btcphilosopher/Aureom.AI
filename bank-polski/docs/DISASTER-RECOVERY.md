# Backups and recovery

PostgreSQL holds everything of value. Redis holds counters and a copy of events and can be lost. The services keep no state.

## Aims

| Event | Data lost | Time to recover | Means |
|---|---|---|---|
| A service or machine fails | none | seconds | two copies of each service |
| The database server fails | none | minutes | synchronous replica |
| The site is lost | seconds | under an hour | replica and WAL archive at the second site |
| Data is destroyed by mistake or attack | up to the chosen moment | hours | base backup and WAL archive |
| The archive is lost too | up to six hours | hours | encrypted dumps with object lock |

These are the aims the design allows. The bank has to confirm them in exercises. The replica and the WAL archive belong to the database platform and are not part of this repository. The encrypted dumps are.

## Restoring a dump

The script checks the checksum, decrypts and restores into a new database. It never writes into an existing one. It runs as administrator of the database.

```bash
PGHOST=... PGUSER=postgres PGPASSWORD=... deploy/backup/restore.sh bankpolski-20260612T200000Z.dump.cms backup-key.pem bankpolski_restored
```

```bash
BP_DATABASE_URL=postgresql://bp_app:...@.../bankpolski_restored ledger-engine verify
```

Switch the services to the restored database only when the verification reports `"ok": true`:

1. Stop the gateway, the worker and the end of day.
2. Change the database address in the vault and restart the services.
3. Compare the payments of the lost period with the payment systems. Their records, not the backup, say what was sent. Enter missing payments again with their original references.
4. Compare the accounts with other banks in Accounting > Bank reconciliation.
5. Start the gateway and the worker.

Restore a backup every month in a separate environment, verify it, and record how long it took. A backup that was never restored is not a backup.

## Difference in the ledger

The alert `LedgerDifference` means that the independent calculation does not match the stored balances, or that a hash or seal is wrong. The services cannot cause this through their own rights, so treat it as a fault or an attack.

1. Do not run the end of day. Stop payments if the difference affects customer accounts.
2. `ledger-engine verify` names the accounts, journals or seals. Keep the output.
3. Take a backup of the present state as evidence.
4. Find the last good state: restore earlier backups and verify them.
5. If a balance is wrong and the entries are right, the entries count. Correct it under supervision and with a record.
6. If entries were changed, restore from the archive to the moment before, and bring in the security officer and the auditors. Reporting duties (DORA, KNF) may apply.

## The end of day stopped

Each step is complete or did not happen. Read the error in Administration > End of day, remove its cause and start it again. It continues with the step that failed. The bank keeps the old business date until all steps are done.

## Lost keys

Without the master key, PESEL numbers, identity documents and second factors cannot be read. The ledger is not affected. Keep the master key and the private key of the backups in two places, separate from the backups, each needing two people.

## Exercises

| Exercise | How often |
|---|---|
| Restore a backup and verify the ledger | monthly |
| Change to the replica | quarterly |
| Move to the second site, with payment systems | yearly |
| Difference in the ledger, on paper with all involved | yearly |
