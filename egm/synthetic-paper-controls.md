# What Pause stops and what Drain additionally does

This offline rehearsal applies a checked, authored command to the **actual
local paper simulator** at a between-actions cut. It does not stop an
existing worker, implement operator authentication or a transport, offer
controls in Omarchy, use real data, connect to an account or write persistent
state. The older fictional command/receipt and process-loss tests, direct
Drain rehearsal, snapshot wire and fenced paper recovery are unchanged.

## Run the closed fixture

On a trusted x86-64 Linux checkout with procfs, use the Release Replay binary
from the [offline quickstart](../README.md). Retain the authored request pin
independently; hashing an unknown local file is not verification.

```bash
f=fixtures/synthetic-paper-controls
dotnet "$dll" synthetic-paper-controls fixtures/synthetic-quotes.jsonl \
  "$f-primary-scenario.json" "$f-primary-policy.json" \
  "$f-continuation-scenario.json" "$f-continuation-policy.json" \
  "$f-trust.json" "$f-requests.json" \
  b47aba41321628b579b94bb852ff9334e45f64cf89d05bc58d094b2e796a5ea2
```

The trusted role is the exact compiled fixture, not anything asserted by the
request file. It independently retains the full native paper run, epoch,
revision and snapshot digest obtained from the pre-existing native checkpoint
path. The request's explicit precondition must match that retained tuple, and
the actual native head must still be there for a **new** command. The receipt's
small control revision is not the native paper action revision. The paper
frame remains unchanged across the control itself; the independently observed
native working order and entry gate show what changed. Unknown or out-of-scope
commands, false provenance, missing grants, old epoch, stale prerequisites
and altered retries have no effect; a well-formed denial shows no receipt.

The two exact scenarios share the same key events. The continuation also
contains ordinary simulated operator cancel/reconcile actions.

| Fixture arm | What happens at the cut | What the later native tape shows |
| --- | --- | --- |
| Pause | Blocks new buys, leaves the working buy alone | A late fill from the existing buy takes held from 2 to 3 and reserved from 2 to 1. Its unsolicited cancel confirmation is rejected. The sell is rejected for the occupied order slot, not because Pause bans exits. The fixture ends with unresolved exposure. |
| Graceful Drain | Blocks new buys and requests cancellation without releasing the reservation | The same late fill still applies. The scripted terminal cancellation clears the last reserved unit. A reducing sell is admitted; its stale-quote fill is rejected and a later Ready quote permits the actual fixture exit. |
| Pause, with later ordinary reconciliation | Same initial Pause; explicit native cancel request and confirmation happen later | Entry remains paused and an otherwise admissible fresh buy is still rejected. The reducing sell, stale-fill refusal and later eligible fill all work while paused. |

A result with no held or working units is a fact about this completed
fixture, **not brokerage flatness, verified protection, a drain handoff or
safe shutdown**. The other result explicitly retains unresolved units. No
exit is created merely by asking to pause or drain.

A current and exact retry returns the same checked original receipt without
applying again, even after the native action cursor moves. One authored
attempt models an unobserved acknowledgment; this is not a new process-loss
or durability proof. Each arm runs once in memory. There is no Resume,
Flatten or external control route. Whole input admission and native
preflight, including the last arm and the entire quote/scenario suffix,
precede all control invocations. The offline suite uses the real entry point
and a separate test-only observer at the actual invocation boundary to
verify that neither a malformed final request nor a native semantic suffix
conflict causes a partial control or output.
