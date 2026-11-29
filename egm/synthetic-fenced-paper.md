# Fence one actual synthetic paper resume step

This finite Linux rehearsal proves a cooperative fence **before** the next
native paper action, not just a lock that decides which already-published
snapshot to retain. Two local processes can reconstruct the same historical
checkpoint, but only the one with the exact currently committed generation,
epoch and head can apply the fixture’s next action. No network, account,
broker, external order, operator authorization, daemon, or live service is
involved.

## Try the closed fixture

Use a trusted .NET 10 Release from this checkout, on a local x86-64 Linux
filesystem with procfs and the supported `flock`/rename ABI. Start with a new
private store. The ordinary checkpoint command and its exact bytes are
unchanged.

```sh
scratch=$(mktemp -d)
mkdir -m 700 "$scratch/store"
quotes=fixtures/synthetic-quotes.jsonl
scenario=fixtures/synthetic-risk-scenario.json
policy=fixtures/synthetic-risk-policy.json

dotnet "$dll" engine-checkpoint "$quotes" --scenario "$scenario" \
  --policy "$policy" --after-actions 4 --max-quote-age-ms 250 \
  > "$scratch/r4.json"

inputs=("$scratch/store" "$quotes" "$scenario" "$policy" "$scratch/r4.json"
        cd495254c10c6115550785c8d103e7e8137a467908680e55a2572dd161eb9c6e)

run=687738012eda09760285fe6b94addd8187f2496ce32b50db17e064acde381747
old_r4=b721a4f8043c2f525b8751f1562b3ee265754b66825b0b7ed3c365295e800c0c
new_r4=faf21ea3d240c620c7d33ca665a7bde65661dc41a69244fb18d7deaf727fd4df
new_r5=4869427cf34ee864b3463ae9dd4b66f9d0ba2b3490c0ae00c2c5196e8d5d513a
dotnet "$dll" synthetic-fenced-paper seed "${inputs[@]}"
dotnet "$dll" synthetic-fenced-paper claim "${inputs[@]}" \
  1 "$run" incremental-fixture-epoch 4 "$old_r4" fenced-paper-fixture-epoch-2
dotnet "$dll" synthetic-fenced-paper step "${inputs[@]}" \
  2 "$run" fenced-paper-fixture-epoch-2 4 "$new_r4"
dotnet "$dll" synthetic-fenced-paper inspect "${inputs[@]}" \
  2 "$run" fenced-paper-fixture-epoch-2 5 "$new_r5"
```

The values are independently kept tuple fields for the frozen fixture. Match
them against the verified operation receipts, not a fresh hash from an unknown
on-disk head. The expected checkpoint file pin above is separate. The quote,
scenario and policy must be the compiled exact synthetic inputs. Read-only
inspection can also check the exact r4 tuple for an indeterminate step.

## Ownership and failure boundary

- **Seed** is create-only. It establishes one private, permanent lock inode
  separate from the atomically replaced head. Subsequent operations never
  create a missing lock, repair a missing/corrupt head, reuse abandoned
  pending files or adopt another store. All operations check the same
  cooperative local lock. Inspection uses a shared read lock; writers use a
  nonblocking exclusive lock. An overlapping caller gets a refusal, not a
  delay-triggered claim. Entering another epoch requires an explicit claim.
- **Claim** permits only generation 1 to generation 2 at the exact recovered
  r4. Under the exclusive lock it checks the caller’s generation, run,
  epoch, revision and native snapshot digest. The held and reserved paper
  state remains unchanged; only the generation and epoch change. No
  nonhistorical action is invoked by claiming.
- **Step** rebuilds the four-action historical prefix through the native
  checkpoint path. Once the lock is acquired, it rechecks the entire expected
  tuple and actual recovered state against the current canonical head. It
  commits an explicit **step indeterminate** head before invoking native work.
  The same process holds that same inode through **one** actual native
  advance, verification of that result, and committed head replacement. It
  cannot call the next action or completion. The result is the original
  one-unit simulated **F2** fill, r5 with 3 held and 1 still reserved for the
  existing working buy. Neither this result nor r4 says the position is flat.
- Only a successfully verified aligned result changes the committed head
  from indeterminate to applied. Faults or interruption may leave that
  indeterminate record with **historical** r4 evidence; it is not a clean
  waiting r4. No claim, retry, reinitialization, or auto-release is supported
  from that state. A committed r5 likewise cannot advance through this finite
  rehearsal. If no success receipt arrives, inspect with the independent
  expected tuple. Do not treat no stdout as proof that an operation did not
  commit or resume an uncertain isolated store.
- The tested boundary uses private file sync, same-directory replacement and
  directory sync on one running OS. It is not a power-loss, disk-full,
  automatic recovery, distributed fencing, hostile same-UID filesystem, or
  exactly-once external execution guarantee. Lock discipline applies only
  to cooperating callers of this fixture protocol.

The independent test starts two actual processes against the same store. It
pauses the stale generation-one worker after preparation. After a separate
invocation claims generation two, the other worker holds the actual kernel
lock immediately before its native call; an independent kernel/CLI contender
sees the lock busy. The second worker publishes the one F2 action and only then does the first worker resume
and get rejected without entering the native-step hook. Additional tests
withhold success after an injected failure or real process kill and confirm
there is no route to treat the persistent indeterminate head as runnable.
