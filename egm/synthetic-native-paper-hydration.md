# Rehearse retaining a native paper book across process loss

This optional, local synthetic rehearsal stores one native paper book,
its actual fills and its accepted and rejected action identities in one
bounded atomic record. The separate evidence project compiles the existing
native processor, ledger, quote gate and local store source. It does not
add a command, friend or package dependency to ordinary Replay.

A fresh authority loads the book without replaying any original inputs.
Its initial state is historical: three held, one reserved on the pending
buy cancellation, two accepted fills, and the entry stop still Paused.
A fresh quote gate, not the saved price, decides whether new fixture inputs
are ready. The next two native deliveries are exact duplicates of a prior
fill and a rejected submit. Neither makes a fill or changes the book.
The actual later cancellation confirmation releases the one remaining
reserved unit and leaves the three held units. The old fill IDs stay intact.

The scoped test project uses the installed .NET 10 SDK and an external
private build directory with an empty feed. The executable is not
registered in the normal offline runner. In an isolated, no-IP workspace,
invoke the bounded test using the trusted existing dotnet host:

    python3 -I -B tests/check_synthetic_paper_hydration.py /absolute/dotnet /absolute/PaperHydrationAuthority.dll /new/private/evidence

The test stops and reaps only its own writer after a successful atomic
commit but before stdout acknowledges it. It then removes its writer-only
staged inputs and starts a different process. An independent exact accepted
head pin, not one learned from the unacknowledged file, allows precise
fixture recovery. Structural declines, ineligible quotes, and a real native
conflicting action each have different evidence. The test records the two
actual heads and received dispositions. The data and old SHA receipts are
synthetic evidence, not permission or an API.

This proves one same-OS, local controlled fixture, not power-loss
durability, restart across cloud hosts, an availability guarantee, market
readiness, funding, live orders, a brokerage reconciliation path or a
database selection. A future store adapter could implement the same
atomic expected-head contract; the fixture does not select one.
