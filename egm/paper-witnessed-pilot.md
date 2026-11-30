# Sample the same synthetic paper run from separate invocations

This finite probe tests a runner and separately invoked witnesses over a
private, trusted shared Linux filesystem. The fixed **120-second** grid
has cuts at 0, 30, 60, 90 and 120 seconds. Each cut runs the same three
bounded, actual native synthetic children: reference, checkpoint, and
resume. Separate witnesses observe cuts 2 and 4, not the intervals
between them. An **8-second diagnostic** is for negative and regression
tests. Neither is a day-length mode, continuous engine, independent
financial trial, observed market latency, or a claim about cloud uptime.

## Precommit one physical run

Prepare the [clocked pilot's pinned plan and Release](paper-clocked-pilot.md)
and the same exact .NET 10 host. Create four separate, empty, mode-0700
directories owned by the invoking user, all outside the checkout:

- `J`: native runner journal
- `X`: transient challenge exchange
- `R`: witness receipts
- `T`: independent registration, outside all of `J`, `X`, and `R`

Use canonical paths without directory aliases, symlinks or nesting. The
probe requires Linux descriptor-based `statx` and real birth time for
these directories. It binds the receipt and registration roots to the
intent before the runner starts. No inode-only or mutable timestamp
fallback is used. Replacing a path, relocating its contents, lacking a
birth timestamp, or restoring an earlier copy is a failure, not transfer
or recovery of the running probe.

Before starting the runner, use a separate command to capture the
intention SHA-256. Retain it outside all four directories:

```sh
python3 -I ops/paper_witnessed_pilot.py intend sampled-120s "$plan_sha" "$R" "$T"
python3 -I ops/paper_witnessed_pilot.py run "$plan" "$plan_sha" "$release" "$dotnet" "$J" "$X" "$R" "$T" "$intent_sha"
```

The intention binds the exact plan and a fresh opaque nonce and expires
for initial claims. Only one runner can create its claim, even if
another contender uses a separate journal. A surviving claim is never
reclaimed. The runner later returns a **candidate**, not witness approval.

## Independently register the actual claim and header

After the runner publishes `run.json` and before the first challenge,
use a different invocation to verify the actual header, physical roots,
and create-only `claimed.json`. Registration must complete within the
first challenge's finite window, strictly before the 60-second cut:

```sh
python3 -I ops/paper_witnessed_pilot.py register "$J" "$R" "$T" "$intent_sha"
```

Retain its returned **registrationSha256** as `registration_sha`
outside the four roots. It binds the exact header and claim bytes; a
local apparently matching claim is not enough. The separate
registration is create-only. If canceled after publication but before
you received its complete returned pin, fail closed. Do not derive a
replacement pin from files, re-register into another directory, or
retry the same name. Use an entirely new plan invocation and intention
when retrying the rehearsal.

## Witness two predetermined cuts

After `slot-1.json` appears and before the 60-second cut, issue the
first challenge. Do the equivalent with `slot-3.json` before 120 seconds.
The issuance independently checks the registered run and exact
predecessor chain, then generates 128 fresh random bits. Retain each
issuance digest. Once the corresponding slot commits, acknowledge it
within the fixed seven-second bound after its scheduled cut and retain
its witness digest.

```sh
python3 -I ops/paper_witnessed_pilot.py issue "$J" "$X" "$R" "$T" "$intent_sha" "$registration_sha" 2
python3 -I ops/paper_witnessed_pilot.py ack "$J" "$R" "$T" "$intent_sha" "$registration_sha" 2 "$issue_2_sha"
python3 -I ops/paper_witnessed_pilot.py issue "$J" "$X" "$R" "$T" "$intent_sha" "$registration_sha" 4
python3 -I ops/paper_witnessed_pilot.py ack "$J" "$R" "$T" "$intent_sha" "$registration_sha" 4 "$issue_4_sha"
```

The runner must see each challenge strictly before the corresponding
cut, after registration and after the validated preceding slot. It
includes the actual registration digest on its observed chain. A late
or missing challenge is never made up. Record names are fixed and
bounded; files are opened without following links. Publication is
create-only, synced and checked at the pending-file commit frontier.

## Verify complete sparse evidence

With all the independently retained digests, including the runner's
candidate SHA-256, run:

```sh
python3 -I ops/paper_witnessed_pilot.py verify "$J" "$R" "$T" "$intent_sha" "$registration_sha" "$candidate_sha" \
  "$issue_2_sha" "$witness_2_sha" "$issue_4_sha" "$witness_4_sha"
```

Verification checks original physical roots, independent registration,
every slot and all three native child proofs per slot, both ordered
challenge/response pairs and terminal timing. Copies, mismatched
generations, unknown clocks or missing outer pins are not recovery
evidence. The only qualified output is sparse observation of the two
acknowledged cuts of that specific local run. This does not authenticate
worker identity or protect against an untrusted process with the same
user permissions; the device/inode/birth binding is a host-local
physical check, not a portable or cryptographic identity. It cannot
prove retention across a VM change, an always-on engine, or the
unobserved elapsed intervals.
