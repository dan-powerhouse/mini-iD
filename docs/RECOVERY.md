# Recovery drill

Acceptance 85 and 102 and production gate G04 require a restore in an isolated environment. The disposable drill exercises recovery of Registry and Auth data and the Storage bytes for a pending Exchange import.

## Run the drill

Use Python 3.11 or later, Docker, Supabase CLI 2.76.8 and Deno 2.9.6 on a test machine with the local Supabase ports and the test adapter port 8000 free.

```sh
python3 tests/supabase/recovery_drill.py --confirm-disposable
```

The runner starts a new local stack with a generated project ID, applies the migrations and creates synthetic accounts. It captures a custom-format PostgreSQL archive of the `public` and `private` application rows and the selected Auth account, identity, OAuth client and consent rows. The backup excludes sessions, the cursor signing key, opaque API credentials, opaque rate counters, the OAuth discovery window and the live maintenance flag. It downloads the private ZIP from Storage into the same temporary directory and records SHA-256 digests of both files.

It takes the database snapshot in maintenance mode, removes the source stack, and provisions an empty, isolated destination. After digest verification, it restores the database in a single transaction and uploads the ZIP through the private Storage API. It signs in afresh, verifies tenant and Storage isolation and checks the restored audit history. The pending import must commit, and a fresh OAuth token must read the imported record through MCP. Revoking the restored consent must deny the following request. The destination retains its new cursor signing key and independent maintenance state, restores the source maintenance event and rejects the source's opaque token.

The test uses no hosted access token, project link or storage credential. The runner stops only the randomly named projects it created and removes the temporary backup files when its run ends. The workflow is configured for relevant pull requests, manual dispatch and a monthly run on the default branch. Its elapsed time measures a small synthetic restore.

## Backend maintenance

The database switch closes new Data API transactions. The MCP and Exchange adapters depend on those checks and return 503 for previously authorized requests during maintenance. Direct administrative PostgreSQL access remains available throughout. The state and its audit history live in private tables. Enable and disable are idempotent and an actual change records the database login.

Use an administrative PostgreSQL session from the recovery environment. Select the database via `PGHOST`, `PGDATABASE` and `PGUSER`. Supply credentials through the approved secret store or a restricted `PGPASSFILE`.

```sh
bash ops/maintenance/application-maintenance.sh status
bash ops/maintenance/application-maintenance.sh enable
bash ops/maintenance/application-maintenance.sh disable
```

After enabling, verify 503 on an authorized Data API read, a direct write, both MCP credential types and Exchange. Allow in-flight transactions and file operations to settle before capturing incident data. Revoke affected credentials, repair the issue and validate the recovery environment before reopening. Credentials that are still valid can use their existing grants after reopening.

The switch covers PostgREST and the application operations that depend on it. Auth recovery, raw Storage access, Realtime, background activity and the public MCP discovery metadata have their own boundaries. Privileged Storage credentials must be contained separately. Cloudflare maintenance routing, Under Attack mode and hosted validation remain part of the release incident drill. [Supabase Data API scope](https://supabase.com/docs/guides/api/securing-your-api)

## Production recovery acceptance

Use a new, isolated project for the hosted restore. Maintain a copy of the production infrastructure and Auth configuration in version control, along with an independently accessible administrative recovery account. Record which project, backup time, migration revision and object inventory the restore uses.

1. Restore the selected Supabase database backup or PITR point. Inventory platform settings, extensions, queue state and external jobs before enabling services that can send requests or process messages.
2. Recover private Storage objects from the corresponding inventory and verify byte digests. Supabase database backups cover metadata and require separate object recovery.
3. Reissue credentials and reapply Auth and application configuration. Verify the hosted Auth hook, exact issuer and redirects, signing keys and stable passkey RP ID. Treat sessions and OAuth clients according to the incident and account-recovery policy.
4. Validate the Registry, Workspace and Authority workflows, OAuth with intended clients, private file handling and administrative access while the destination remains isolated. Record data loss against the agreed recovery point and elapsed time against the agreed recovery target.
5. Switch the public routing only after acceptance. The incident runbook must account for traffic to the APIs and MCP while the recovery target is being evaluated.

The drill currently restores a synthetic logical snapshot. Hosted backups and PITR, the production Storage inventory, configuration of external services, passkey recovery, incident containment and routing cutover still need an authorized exercise.

[Supabase backups and project restore](https://supabase.com/docs/guides/platform/clone-project)
