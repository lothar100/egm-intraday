# Rehearse a lost acknowledgment on a native paper submit

This closed Linux fixture loses a client **after** the native paper
authority accepts its one sealed buy, but **before** the client sees any
acknowledgment. A fresh, read-only client can find the same working order
at the still-running synthetic authority. It cannot place another order,
refresh an authorization, or reopen entries. This is not a broker adapter,
automated account recovery, durability of the authority, or permission
to trade.

With the local .NET 10 SDK and Python 3.11+, build and verify an exact
trusted checkout with no outside sources:

```sh
evidence="$HOME/egm-lost-paper-submit"
bash tests/run_offline.sh "$evidence"
replay="$evidence/build/bin/Egm.Replay/release/Egm.Replay.dll"
authority="$evidence/build/bin/Egm.PaperSubmitRecoveryEvidence/release/Egm.PaperSubmitRecoveryEvidence.dll"
python3 -B ops/rehearse_native_submit_recovery.py "$replay" "$authority"
```

The helper starts and reaps only its owned direct children. The native
role and private internal client modes are controlled parts of this
fixture, not public endpoints or a general transport. No external host,
network, credentials, order or executable deployment is used.

## What the two live local processes prove

1. The previous Release command produces the independently expected r1
   checkpoint. The new native authority captures the exact quote,
   scenario, policy and checkpoint bytes from bounded regular files
   without links, checks all physical quotes, and reconstructs the one
   historical rejected action C0. The r1 frame has no holding or
   working order. A fresh ephemeral authority-instance ID is separate
   from the run's deterministic frame identity.
2. The original client retains one private, create-only prepared attempt
   (file and parent directory sync) before writing its dispatch. Its
   exact identity includes the endpoint instance, run, epoch, scope,
   instrument, predecessor, attempt, correlation and fixed C1/B buy
   order of four units. The supervisor independently holds the expected
   body digest, rather than deriving trust from the stored file.
3. The accepting authority calls the actual native `Advance` once,
   beyond the historical prefix. A private instrumentation message
   to the supervisor verifies accepted C1 and exact r2. The typed
   authority state has **0 held, 4 reserved/working buy leaves** and
   no fill. The supervisor never delivers this message to the client's
   separate result pipe. It signals and reaps the original client,
   still without any acknowledgment bytes delivered. The authority
   remains alive, and the client's only retained file is its original
   prepared attempt.
4. A fresh process checks that retained attempt and issues exactly one
   read-only query with a new lookup identifier. The query relay only
   forwards the fixed lookup shape. The authority compares it with its
   accepted request association and reads its actual native typed state
   again. It never takes another native step. An exact reply reconciles
   **presence of this synthetic working order only**. The dedicated reply
   pipe must deliver exactly one complete LF frame and then EOF within one
   bounded deadline. No match is published on an extra or partial reply,
   or while a perfectly shaped reply could still be followed by another.
   Query-ready
   replies and private acceptance instrumentation are distinct wire
   messages. Open leaves do not become a fill, a released reserve,
   a flat position, or routing permission.

A second independently constructed authority really accepts B at the
same frame digest and with the same visible quantities. It still cannot
supply evidence about the original attempt because it has a different
instance and dispatch association. The included controls also show
**unknown** for stale lookup ID, old r1 evidence, wrong attempt,
wrong leaves, ambiguous or absent reply and authority loss. Even a
finite empty lookup doesn't mean it is safe to retry. A duplicate
dispatch or unknown operation after the sole permitted action cannot
reserve again. Both exact and unknown results leave the closed fixture
without a dispatch path.

Everything is trusted, local, and bounded. Output is published only
after the rehearsal, its controls and owned cleanup succeed. This
proves one client process-loss boundary on the running host, not power
loss, supervisor or authority restart, adversarial same-UID files,
durability of paper orders, or exactly-once broker behavior. Existing
Replay commands, checkpoint/receipt bytes and portable profiles remain
unchanged.
