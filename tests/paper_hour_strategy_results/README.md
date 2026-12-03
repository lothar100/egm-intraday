# Recorded Hour strategy P&L

The opt-in Hour Paper view shows the two strategies' own realized,
unrealized, and total P&L at the displayed cut. These are synthetic
quote units from a recorded native run, not USD, a ranking, or an
account balance. Each side pays a modeled 0.01 per filled unit.
Unrealized and total are unavailable when an open position has
no current usable bid; realized stays known and a flat strategy
has zero unrealized P&L.

The new Preview modes take **raw binary stdin only**, through EOF:
two exact LF-terminated JSON records from the ordinary native
`capture-synthetic-paper-hour-owners` producer. They will not accept
paths, altered lines, mixed receipts, or partial input. The headless
mode emits all 721 Paper bodies as JSONL; the GTK mode uses the
usual Hour window and playback clock and still requires compatible
Linux Wayland. No launcher or existing Hour or owner-proof route changed.
These digests pin a fixture, not the provenance of the invoking process.

With isolated ordinary Release builds of the native producer and
baseline and candidate Preview DLLs, run:

```
python -I -B tests/paper_hour_strategy_results/verify.py NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL NEW_EVIDENCE_DIR
```

The witness compares the two Preview builds against the same native
pair, tests fragmented and malformed input and clock transitions,
and independently reconciles both books using the pinned native plan,
accepted fill prices at their original cut, and integer-cent FIFO.
It verifies Windows production headless intake and Windows refusal of
legacy filesystem and GTK modes. For the baseline view comparisons
only, on Windows it uses digest-pinned test hydration. This does not
measure GTK fit, wrapping or contrast, qualify a Linux/Omarchy launch,
prove an hour elapsed, fetch market data or affect paper decisions.

