# Preview and explicitly confirm a synthetic Flatten fixture

This closed rehearsal shows why reading a position, confirming a reducing sell,
observing its fill, and deciding the lifecycle of a service are different
events. It is not a Flatten control on an existing run, a trading API, a
command endpoint, an Omarchy feature, a consent or authentication mechanism,
or a way to submit orders. It knows no account, real data, credential, external
service or open position. The separate execution is in memory; there is no
persistent approval, restart guarantee, broker reconciliation or safety claim.

The offline runner builds `build/bin/Egm.FlattenEvidence/release/Egm.FlattenEvidence.dll`
in its evidence directory. Use .NET 10 on a trusted x86-64 Linux host with procfs.
This separate program links the same locally built Replay assembly; no prior
Replay mode loads it and neither portable demo includes it. It captures bounded
ordinary local inputs without following symlinks. The trusted quote, policy,
scenario and authored lab schedule pins are compiled; retain the independent
request-file SHA below rather than deriving a trust decision from unknown bytes.

```sh
q=fixtures/synthetic-quotes.jsonl
f=fixtures/synthetic-flatten
dotnet "$flatten_dll" preview "$q" "$f-scenario-v1.json" "$f-policy-v1.json"
dotnet "$flatten_dll" rehearse "$q" "$f-scenario-v1.json" "$f-policy-v1.json" \
  "$f-trust-v1.json" "$f-requests-v1.json" \
  d2d4318823941eb092603fec3a1ba6eb10c71f2836f288d92092a7c64befedaf
```

## Separate the view, the authority facts, and the action

- In the verified single-instrument long-only native run, a synthetic buy of
  three and its recorded fill are the first two actual native actions. At
  revision 2 the same live fixture object has three held units, zero reserved,
  no working order, and an open entry gate. Proof of this position is not
  proof of an exit order. The preview reads the same native state twice with
  no additional action. It binds a separately declared scoped observation,
  the full run/epoch/revision/frame digest, actual entry/working state and
  exact L3 raw quote hash, source, receipt, next physical observation, and
  one pinned adjacent synthetic reducing sell. It is not a token or a grant.
- The independently pinned trust fixture supplies the scoped observation,
  one exact typed approval and dispatch slot, model/chat versus operator
  provenance, time, authorization status, dispatch/observation order and
  acknowledgment visibility. The request can only assert facts and cite an
  approval: altered identity, scope, order, action, quantity, run, epoch,
  revision, digest or copied approval cannot create permission. An author
  saying “operator” in a request supplies no provenance. Malformed final
  inputs, including roster or clock inconsistency, refuse before any native
  step and emit no report. Well-formed denied attempts all have the same
  `unavailable` result and null receipt; fixture-state diagnostics are
  separate, not a proposed client disclosure.
- The only consent in this program is authored test evidence. All local cuts
  are integer 100 ns ticks from 2026-01-05 14:30:00 UTC, not elapsed or secure
  time. The L3 source is at .250, receipt at .300, and the next physical
  receipt at .350. The as-of proof must be strictly between the latter
  two receipts, not tied or backdated, and source age must be at most the
  fixture-only 64 ms. The example separate scope observation is .3000001
  and the preview .301. The one authored approval has an inclusive
  .305 start and exclusive .315 cutoff. These are illustrative fixed
  numbers, not risk, operating, or production choices.
- On confirmation the exact native and independently supplied scope, state
  and entry mode must still match the preview. Actual Pause can change the
  entry gate without changing the frame itself. An independent test rebinds
  the real native epoch with the same held units. Both invalidate an
  outstanding preview. An absent/contradictory scope, existing working buy
  or cancel-pending buy, stale/clock-ineligible preview or closed gate is not
  assumed safe. No deny arm advances past its opening prefix. There is no
  automatic pause, cancel, alternate price/size or substitution of another
  approved request. Fixture-only Pause/Drain and epoch changes in the report
  are deliberately introduced interference tests, not effects of Flatten.
- The only positive arm runs one already-sealed adjacent `.Advance(out)` on
  the same native authority in the same synchronous turn. Its historical
  receipt describes **submit, not fill**. The first acknowledgement is
  unobserved in the fixture. Exact permitted retry before expiry can read the
  same original receipt, not rerun the sell. Changed/revoked/expired/stale
  retries, and retries after later fixture fills, do not restart the gate.
  The state exists only during this single rehearsal; there is no durable or
  external exactly-once claim.

The actual recorded native steps are: authorized adjacent submit H3/W3; Ready
partial fill H2/W2; halted and stale attempted fills rejected with H2/W2
unchanged; then the later Ready fill H0/W0. No application or command alone
asserts flatness. Even H0/W0 at this finished fixture is not a broker position
observation, verified protection, completed drain, or permission to stop a
service. The old Pause/Drain, replay wire and portable-demo formats are unchanged.

The suite checks distinct original Replay and Flatten executables, exact
four-file native opening independently, short-circuit coverage through EOF,
independently perturbed trust and requests with an observer immediately before
each actual native Advance, current age/deadline boundaries, working and
interference cases, and exact golden outcomes. No real order, account, service
or display is exercised.
