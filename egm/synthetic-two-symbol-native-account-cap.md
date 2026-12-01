# Explain why one synthetic symbol's buy waits for another's leaves

This optional finite paper fixture uses one local serialized coordinator and
two existing native paper processors, one distinct scoped book per symbol.
It tests a fictional shared cents cap, not a real account, market, balance,
buying power, fills after costs, market risk or trading authority.

Both ceiling arms create their opening units through the same guarded native
submit path from flat. A pending cancel still contributes its working buy
leaves. A late actual fill moves those units from leaves to held without
freeing room. Only the actual previously scoped terminal cancellation
releases the exact remaining leaves. A duplicate denial or terminal retains
its original reason and may not reenter native, refresh clock or credit room.
The fresh B order follows both actual quote dates strictly after the old
A cancel receipt. A native quote alone or an accepted submit never fills.

The 700-cent equality arm can open the distinct B order; at 699 it cannot.
Both arms preserve visible diagnostic positions when either source is stale
or its actual Ask is beyond the fixed fictional basis; current gross and
room then become unavailable, not zero. B's independently sealed actual
fill uses the native Ask 1.95, not a prior lower mark or its Bid.
Amounts are fixed whole-cent basis times held plus still executable native
buy leaves at the shared observed frontier; no sell/short branch is implied.

Restore and build with the existing trusted local SDK, cleared feeds, and
both `-p:EgmTwoSymbolNativeAccountCap=true` and a fresh, absolute private
`--artifacts-path /private/evidence/two-symbol-account-optin` outside the checkout.
Then run the true flavor with `rehearse-native-pair <plan> <plan-sha256>
<quotes-a> <a-sha256> <quotes-b> <b-sha256> <actions> <schedule-sha256>`.
Two exact fixed profile vectors are independently sealed. Original A/B
order matches symbol lexical order. Nonlexical profile A=SYNTH-Z and
B=SYNTH-G checks that declared instrument roles, not string sort, govern
both actual ledgers. Values and timeline stay same; not new physical market
evidence. Actual tape swaps, mixtures and caller repins are refused.

The original ordinary command and default/explicit-false projects do not
compile or dispatch this source. The stand-alone opt-in proof is not in
the ordered whole and cannot authorize an installer, a connection, a
trade, a real position, spending or handoff.
