# Synthetic flow-neutral observed drawdown to native entry Drain

This separate opt-in exercise models one fictional native paper book from
complete finite quote, settlement, and native action inputs. It has no real
account, model, authority, runtime service, payment, or trade. Old absolute
marked-loss controls and the old flow-only drawdown report are still separate.

The same pure mark calculation is compiled from one source for this study and
the old flow-only diagnostic. This scoped lane uses exact integer cents:
native input and actual native fill quotes remain major-unit decimal prices,
which must convert to integral cents without rounding. Only paired, observed
synthetic settlements affect signed flows. Pending commitments do not.
Subtracting flows from the marked level prevents a withdrawal from tripping the
stop or a deposit from masking a real fictional drawdown. Held-without-current
Ready Bid is unknown, not zero; the observed peak is historical. It is not a
statement about continuous coverage or external account equity.

When a checked physical quote reaches the observed drawdown threshold, its
observer calls the real native entry Drain before same-cut order actions. The
existing working buy stays reserved and may still partially fill while
cancellation is pending. Only the real terminal confirmation releases the
remaining working leaf. A later explicit reducing sell uses native fill and
may leave exposure. No reopen, automated reducing sell or flatness claim.
Post-fill marks retain accounting at the exact phase, not another control
mechanism.

Build only the separate project `src/Egm.FlowNeutralEntryStopEvidence` with
`EgmFlowNeutralEntryStop=true` and an absolute, outside-checkout artifacts
directory ending `flow-neutral-entry-stop-optin`. Invoke its sole `rehearse`
verb with four ordered absolute file/saved SHA-256 pairs and the authenticated
plan as the last pair. See the manifest in the fixture directory. Regular
Replay does not contain the route or grant this friend.

Run `tests/check_synthetic_flow_neutral_entry_stop.py` with the .NET host,
new DLL, compiled test-only `tests/flow-neutral-entry-stop/ActualEdges.cs` DLL
and a new private evidence directory. The observer tests execute the compiled
new study and separately check the real pre-control and pre-Apply edges.
Three exact branches cover equality with and without synthetic settlements,
and a threshold one cent above the observed drop. The final active buy in
the below-threshold run and remaining exposure in the other runs are explicit.
Older Flow, absolute LossStop including restart, and ordinary builds are
independent compatibility controls; this is not an official whole-run result.
