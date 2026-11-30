# Inspect recorded paper actions on the Hour chart

This is the managed chart activity and selection model for a future
Charts integration. It is not a new window, launcher, app release, or
trading control. Existing launch routes, full Hour and archived marker
formats, clocks, and the frozen unified app do not use this change yet.

The caller supplies the exact `NativeWindowPlan` being displayed and its
already validated same-invocation owner state. The model does not open
a file or call the native engine, build a second plot, consult a second
clock, or maintain any trades. It uses that frame's current cut and
existing normalized viewport. The projected chart has two separate
layers:

- **Fill marks** are accepted native TEST simulated fills, placed on
  the actual Ask (buy) or Bid (sell) point at the exact physical row.
  The labels state the executable side even without color. There is no
  fill from a submit, cancel, rejection, missing quote, or price change.
- **Activity rail** is unpriced. It shows recorded submit, cancellation
  request, confirmation, accepted fill, or native refusal at that
  cut. A fill's rail item references the same identity as its mark; it
  is not a second execution. The account-wide cap is absent unless
  evaluated. An accepted request is not a cancellation confirmation.
  Stock and crypto tracks remain fictional independent price series
  with no TEST events, marks, or order selection. Their supplied plot
  still has to match their own captured prices, gaps, axes, and scale.

A visible event can be inspected using its native action key and the
opaque handle of the exact frame. A fresh frame invalidates old
handles. Selection can survive an ordinary forward update while the
event remains visible; restart, rewind, switching symbols, or ageing
out clears it. Selection does not drive the timeline. An accepted
owned order shows exact prior history as of the displayed cut, marking
the steps before the visible plot. It separates the event's before and
after book, the selected order now, and the currently working order
(which may be a different owner or order). Both owners' actual held
quantities are separate from the shared hold and buy reserve; the
view does not infer per-owner reserves. “Now” means the displayed
historical cut, not any present account. A rejected attempt has no
accepted-order lineage.

For example, selecting fill F02 at cut 61 shows B01 with one buy unit
still pending cancellation. The later confirmation C01 first enters
that history at cut 71. B01's historical fill marker is not a claim that
a displayed working sell belongs to that buy. The model contains only
history available through the selected cut.

## Independent no-display check

The opt-in `tests/paper_hour_chart_activity_guard.py` takes the built
Preview DLL, the actual retained paired Hour/owner JSONL, the actual
separate fictional companion capture, and a fresh scratch path. It
checks all 721 historical chart prefixes with an independent exact
rational coordinate oracle, verifies all 34 actual action types and
11 accepted fill coordinates, and tests real typed selection without
deploying, opening a window, waiting a physical hour, or changing any
app package. The existing ordered offline suite does not discover this
optional test. This code makes no provider, model, live data, account,
trade, or fee change.
