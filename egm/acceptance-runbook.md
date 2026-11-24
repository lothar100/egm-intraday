# Offline acceptance and data gates

From any working directory, run `bash /path/to/egm-intraday/tests/run_offline.sh [new-evidence-directory]` with the .NET 10 SDK, Python 3.11+, Bash and GNU coreutils already available on Linux. Without an argument the runner creates a private directory under TMPDIR (default /tmp). With an argument choose a path whose parent already exists outside the checkout. It refuses to overwrite or remove existing paths, and does not install anything. Use a network-disabled workspace if you require the runner to be technically incapable of external access. Its isolated CLI home and explicit empty NuGet feed keep restore on the installed SDK; the runner itself does not change firewall policy.

An evidence directory has a PASS file only after all registered suites succeed. The independent suite log, installed versions and Release build/restore logs are separate from the reference report hashes. Failed runs keep their files but must not be treated as complete. Verify archived report bytes with `cd reports && sha256sum --check ../reports.sha256`. Matching reports across runs establish reproducible synthetic behavior, not service availability. Build and stdout logs may contain paths or timings and are not expected to match byte for byte.

## For a recorded-data replay

Before obtaining data, obtain separate permission for the chosen service and dataset. Require quote-only records or account export by the owner; do not request trading or account-wide scopes just to inspect bid and ask. Prefer an authorized immutable local capture. Record the source, schema, local byte fingerprint, usage and retention rights, instrument/session, timestamps and clock domains, sequence domain, status semantics, and whether snapshots are actually complete. For provider-system time, preserve its identity; do not call it Buddy-local timing or silently round nanosecond input. Source-clock-only snapshots may aid descriptive analysis but do not establish receipt-time replay readiness. Run capture-readiness before freezing the analysis protocol. Provider credentials or restricted data never belong in the repository or evidence package.

## For a separate live timing rehearsal

Get approval first for one identified read-only market-data route and explicit bounds, avoiding execution and account data. Decide window, symbol, quote age coverage, receipt clock, gap/reset semantics, reconnection criteria and what data can be retained. Distinguish observed inter-receipt gaps from provider outage/dropped events. Fills stay paper; this does not grant deployment, brokerage or order authority. Synthetic reconnect tests do not satisfy this gate. A real-market study also needs a separately frozen cost/fill protocol and chronological evaluation selection.

Astra review advised fail-closed suite discovery, package source isolation, stable hash artifacts separate from mutable logs, no-clobber evidence and an end-of-run pass marker.

Cloud verification: two Linux runs with external network sockets denied, one from an unrelated working directory to a path with spaces and one using the default directory, produced identical manifests and verified 11/11 report files. The fixture suite was 11 at this checkpoint. A pre-existing symlink and repository-internal destination were refused. Using a deliberately failing local SDK stand-in did not create a PASS marker. A separate fresh-context Astra review confirmed that nested suite failures through the log pipeline fail closed and clarified the Python version required for UTC fixture parsing.

The optional [MBP-1 handoff inspector](historical-sample-handoff.md) describes the smallest proposed file-only historical test and its explicit authorization/precision limits. Only synthetic stand-ins have been used.
