# Process loss between a fictional request and its receipt

Original plan §05 step 3, §11 and §12 distinguish a received request from an
applied state transition and require the original result on an exact retry after
a lost acknowledgment. The existing [in-memory command evidence](synthetic-command-evidence-review.md)
still makes no durability claim. This separate Linux test uses its exact same
typed decision, including principal, action/scope grant, original approval,
current authored epoch, and receipt encoding. It does not authenticate anyone,
run a control bridge, manage real or paper positions, dispatch Pause/Drain
outside its small fictional record, or add a new Replay command.

The test-only controller chooses a current observer cut from the two exact
existing authored fixtures; the cut and the request can neither invent nor
extend a grant. The controller is part of the experiment, not a caller-facing
clock or an operational authentication provider. Different cuts demonstrate
fixture as-of results, not secure tracking of time in a real system. All
records and "receipts" describe fictional evidence. The original fold uses authored
acknowledgment loss for its projection; this test instead loses a real subprocess
response after the same typed decision, so an authored flag does not hide it.

## Ordered local process proof

- Enroll a new private store and keep a stable writer lock. There is one
  canonical committed file holding both the fictional state and the original
  exact typed receipt record (or no receipt). The checked native Release builds
  the only allowed slots from the pinned fixture, fictional scope and the same
  pure decision used by the in-memory fold. The harness passes it the one
  captured committed file, not any pending file. Corrupt, missing, foreign,
  partial or changed inputs do not enable a fresh initialization at that path.
- A new effect needs current revision evidence. A valid exact retry needs
  current trusted principal, grant, exact approval and epoch; this check
  precedes lookup and receipt disclosure. The old expected revision then does
  not cause reapplication or block the exact retry. Ineligible, changed, stale
  fresh requests, revoked/expired or prior-epoch requests have the same null
  projection whether a receipt exists or not. At most one request can commit
  in any case. A valid test outcome is not an applied real command.
- Lock and write a same-directory private pending file, flush and fsync it,
  replace the joint state/receipt filename, and fsync the directory before
  output. Reopening can never promote pending bytes. Before replacement,
  stop and kill the actual worker: the committed original revision 7 stays
  byte-identical even though an exact pending revision 8 exists. An exact
  retry then commits once. After replacement and directory sync, stop and kill
  the actual worker before any response: revision 8 and its receipt already
  share the committed bytes. A fresh worker returns the same original receipt,
  never a second effect. The OS supervisor observes SIGSTOP on the target PID,
  then SIGKILL and no partial receipt. Where available, the writer also
  proves a failed stdout delivery on `/dev/full` keeps the same committed receipt.
- Concurrent exact requests return the same receipt. Distinct approved
  Pause and Drain requests with the same opening revision have one winner.
  A separate Drain case proves the counterfactual winner is a
  `drainRequested` state, not drained, flat, or a verified safe shutdown.

From a trusted local checkout, use the normal `tests/run_offline.sh`. To repeat
just this proof with an already verified local Release:

```sh
python3 tests/verify_command_loss.py "$dll" "$reports"
```

The test builds only a separate host with the installed local .NET 10 SDK
and empty package sources. It derives its retained Release pin before starting
any workers, and each worker stages that same four-file pinned package. The
single evidence report is `synthetic-command-receipt-loss.json`. Do not run
the private test worker against a real system or treat its internal plan as
a committed receipt. This tests process loss on a running Linux OS and a
cooperative private store, not host/power loss or filesystem rollbacks,
secure time, actual authorization or exactly-once effects on a real service.
