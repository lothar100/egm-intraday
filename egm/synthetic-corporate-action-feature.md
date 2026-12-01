# Synthetic point-in-time split-price research feature

A closed, read-only replay projects research returns without contaminating raw
quotes or simulated execution. It demonstrates neutral 2:1 and 1:2 splits, a
separate hypothetical +2% move, and two otherwise identical prefixes whose
unseen factors differ. These are invented fixtures, not market observations,
performance, guidance, adjusted execution, accounting, or position conversion.

The product captures six separately pinned local roles: contract, reference
requests, basis observation, factor observation, raw quotes, and an independently
enrolled plan. Each path is an absolute physical regular file with its lowercase
SHA-256. The CLI takes these twelve positional values in that exact order. Only
the six enrolled plan digests are accepted. Role paths and digests for each
sealed profile can be read from the fixture manifest and the corresponding
plan. No oracle files are product inputs.

Built separately with exact `EgmSyntheticCorporateAction=true`,
`UseArtifactsOutput=true`, and a canonical absolute outside-checkout
`synthetic-corporate-action-optin` artifacts directory. The default replay
and its original paper/selector/matched routes remain unchanged. The opt-in
may arrive as an MSBuild property or environment property; it is not a
runtime switch inside the ordinary replay executable.

Every cut is the current raw receiver UTC tick. Basis identity comes only
from independently attributed source/receipt evidence valid at the raw quote
event and received strictly before the decision. Old basis expires on its
own observed interval even if the next label is unavailable. For different
known bases the matched action must also have an effective event no later
than the raw current event and a strictly earlier observer receipt. A
1:1 assumption or future factor cannot fill an unavailable value. Output
retains exact raw sequence, quote event, receipt, bid, ask and LF digest, and
reports the evidence actually used; no run-plan identity or future action
metadata goes in the feature result. Later cuts do not rewrite earlier rows.

Given n new shares per d old shares, current mapped to reference basis is
raw current mid × n/d; reference mapped to current basis is raw reference mid
× d/n. Returns are exact normalized rational strings, with null for unavailable.
This projection never calls order/admission/fill code. The independent offline
focused checker validates literal rows, native quote output, causal prefix
equality and malformed rebinding separately from the product’s enrollment check.
