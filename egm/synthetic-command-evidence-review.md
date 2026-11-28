# Synthetic command boundary evidence

This offline rehearsal exercises the original design's command-boundary acceptance cases (§11,
§05 step 3 and §12). It does **not** implement a control bridge, perform authentication or
authorization of a person, connect to a service, send a command, touch a real account, apply a risk
policy, or exercise a user device. The only transitions are `pauseRequested` and `drainRequested`
on an in-memory fictional target. Neither state means drained, flat, shut down, or that any order
or other process changed. There is no Flatten, place/cancel order, capital mutation, generic
command parser, or credential surface.

Build as in the [offline quickstart](../README.md), then run:

```sh
dotnet "$dll" synthetic-command-evidence-review \
  fixtures/synthetic-command-trust-v1.json fixtures/synthetic-command-requests-v1.json
```

## Separate the fixture authorities

- The Release build recognizes exactly the frozen trust fixture's bytes. That pin is not
  supplied by the caller and does not authenticate the origin of a real observation. This
  *authored* fixture supplies the current fictional epoch, ordered receipt slots, provenance,
  bound principal, expiry/revocation clocks, current revision evidence, narrowly scoped grants,
  and independently supplied exact confirmation facts.
- The separate request fixture has no trusted identity, source, approval, clock, scope, revision
  or state facts. It can propose one typed command intent and reference one approval. A claim
  that a request came from an operator is ignored. Even the exact same approved body delivered
  in a chat, model, news, tool, unavailable-identity or unavailable-authorization slot cannot
  act or inspect a receipt. A read-only principal's own exact confirmation does not make it
  command-capable. Case and capture positions must match the independent pinned order exactly;
  deleting or moving an attempt is malformed, not an alternate history.
- The fictional actor, action capability, target and target mode must match a currently
  effective grant. The separate confirmation must be current and match every typed command
  field: command ID, actor, action, capability, target, mode, expected epoch/revision and
  reason code. First-valid tick is included; expiry and revocation ticks are excluded. These
  small authored clocks are not recommendations for credential or confirmation lifetime.

## Identity, revision and disclosure

1. Only after the current trusted provenance, principal, scope/action grant, exact approval
   and expected epoch match may a stored result be considered. The same ID, typed intent, and
   original confirmation retrieve the original receipt, *before* checking the revision of a new
   action. This handles an unobserved original acknowledgment without applying anything again.
   A different actor, action, target, mode, payload, prerequisite, or confirmation cannot replace
   a recorded ID or disclose its result. A later epoch, expiry, and revocation block even exact
   retries. Rejections do not reserve an ID.
2. A new application needs current revision evidence, the exact server-side revision, and an
   admissible fictional transition. Two distinct approved IDs against the same revision, even
   at one observer tick, are processed in their recorded order; the second cannot silently
   apply to the new revision. No action reverses a requested stop state. Epoch progression is
   independent authored evidence, not an effect of a request.
3. `clientProjections` denote **modeled** result visibility only. All well-formed denials have
   the same generic outcome, null receipt, and no actor, approval/grant identifier, stored-state
   detail, or cause. The separately labeled `internalLabState` is a local test audit to compare
   revision, stage and number of applications; it is not client-visible state in a proposed
   bridge. An unobserved acknowledgment has no receipt. When a valid result is observable, its
   receipt is byte-stable. Its digest covers canonical compact UTF-8 of the domain
   `egm-synthetic-command-receipt-v1` and the ordered `ReceiptBody` fields shown in the report;
   it is not a signature or authorization token.
4. Malformed fixtures produce no report and a generic diagnostic. Reports never echo raw or
   extra request fields. The full authored tape is folded in one process and every new invocation
   independently replays it. This neither persists receipts nor proves restart durability,
   service freshness, actual caller authentication, untrusted transport security, or an
   exactly-once outcome at any external system.

The regression runs both fixtures through the actual Release CLI. It checks modeled
lost-acknowledgment recovery, same-ID conflicts despite independently valid conflicting
approvals, no-disclosure on revoked/expired grants and confirmations and changed epochs,
same-revision races, fake provenance and least privilege, generic malformed-input rejection,
and unchanged modeled state when no action has valid independent evidence.
