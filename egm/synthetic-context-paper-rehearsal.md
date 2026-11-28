# Rehearse contextual vetoes on the existing local paper processor

Build as in the [offline quickstart](../README.md):

```sh
dotnet "$dll" synthetic-context-paper-rehearsal fixtures/synthetic-context-paper-v1.json
```

This finite authored fixture exercises the original acceptance that unavailable required
context can block **new risk** without suppressing independent existing lifecycle evidence
or a separately eligible reducing action. It is not a new paper mode, runtime integration,
provider or market check, account/risk authority, deployment, or order interface.
Only the existing deterministic processor runs on a fixed synthetic scenario; no command,
market-data request, or order leaves the process.

## Bind evidence and put the boundary at the right place

- The Release pins exact whole fixture bytes. Paired calendar arms share the actual quote
  observations, status tape, native history, cap, and new buy proposal. An action binds the
  exact scoped quote by physical receipt ordinal **and** native quote line, using the
  existing typed `QuoteGate`. The status module must prove the matched action anchor is the
  current post-barrier quote, not, for example, a retry of a prior Ready quote.
- The separate status and event evaluators use their original typed rules, not generated
  inspection JSON or mixed identities from separate sessions. A calendar's instrument,
  venue and clock evidence are independently bound. A different venue, missing status,
  unproven time relationship, or old history is not silently replaced by the other lane.
- Scoped non-quote evidence must have been received strictly before the proposed action
  tick. A same-tick status or required event observation with no attested shared action
  order is unknown and vetoes rather than being read as if earlier or being ignored in
  favor of old clearance. The exact bound quote is observed at its native action anchor;
  unrelated venue status cannot supply a tie or clearance. Later calendar facts don't
  change the earlier action evidence. Optional context remains unchanged, even when
  unavailable or tied.
- The synthetic wrapper refuses a context-blocked buy **before** calling
  `PaperOrderProcessor.Apply`. This is a wrapper veto with null native result, not a
  rejection or accepted order in the native processor. Otherwise the actual processor
  applies its own checks; an otherwise clear case can still fail the actual local
  potential-unit cap. A working buy only has reserved paper units. The final candidate
  has no simulated fill and no later action or fill feeding it.

## Independent proof for existing state

- The native processor starts empty. Accepted synthetic seed submission and fill build
  the starting position; the fixture does not inject an inventory number. For the
  reducing case, the processor accepts a one-unit sell and a separate native fill on a
  tradable, Ready quote, leaving two held units **while required calendar context is
  unavailable**. The new buy at the following common anchor is blocked only in the
  relevant arms; the reducing history remains otherwise identical. This is observed
  historical simulation, not a guarantee of real exit execution.
- A separate case preserves an already working buy through a status halt and two halted
  quote observations. The real paper processor records a cancel request with two reserved
  units still outstanding; only the separate authored terminal confirmation releases
  the remaining two units. There is no sale or fill after the halt in that case and
  the two previously held units remain. A later Ready-looking quote alone does not
  issue a new order.
- The report exposes separately the wrapper verdict, actual native callbacks, filled
  units, held units, working orders and remaining reserved buy units. It never infers
  real account state, trading authorization, protection, or a broker acknowledgment.

Other paper, status, and calendar CLI paths are unchanged.
