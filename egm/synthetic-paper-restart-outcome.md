# Inspect a saved synthetic paper restart after a missing acknowledgement

This local fixture distinguishes the saved book from the original worker's
acknowledgement. It cannot reconnect to an engine or broker and never
retries a restart. A previous saved book can still show three units held
and one reserved on a pending cancellation. A verified successor has
three units held and no units reserved after the recorded confirmation.
Both reflect historical paused paper state, not a live balance.

A short, owned rehearsal uses the existing native book and the same
locked compare-and-replace used by the prior hydration fixture. Before
allowing replacement, its trusted local supervisor retains the actual
worker's prepared image digest and exact original intent. The worker
performs a single bounded release, not an automatic replay. One test loses
the worker before release, another after the replacement was synced but
before it could acknowledge, and a third observes the original complete
acknowledgement. The read-only report can tell these saved states apart
even after the worker inputs are gone. No missing receipt is treated as
proof that an action never happened.

The isolated offline verifier requires an already installed .NET 10 SDK,
the trusted pinned host and authority assembly, exact build identity and
private temporary evidence paths. See the scoped test driver
`tests/check_synthetic_paper_restart_outcome.py` for the explicit receipt
roles. This opt-in diagnostic does not change the normal test runner,
Omarchy app, installation, brokers, runtime state service or database.
Local stable file identity and independently retained custody are required.
It does not establish cross-host or power-loss durability.
