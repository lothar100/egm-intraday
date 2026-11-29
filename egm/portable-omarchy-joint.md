# Open the combined paper demo without a checkout

This capsule carries the [Joint Omarchy demo](omarchy-joint-paper.md):
Explorer's bid/ask chart, Detail's authored Jev probabilities and binary
hard-rule bars, Paper's simulated exposure, and the explicitly unavailable
Live view. All four views follow one verified synthetic paper run. This
capsule is distinct from the older paced-only capsule and two-demo suite.
It cannot attach to a service, fetch a quote, call a model, submit an order,
install software or start on another device.

## Export from a trusted build

Use a trusted clean checkout and its separately retained exact commit/tree
and `demo-build.sha256` pin from a successful matched offline run. Choose a
new local output filename outside the checkout. The packager checks the
origin and its tracked helpers and fixtures, the offline completion marker,
and the exact eight tested managed files. It does not build or run the demo,
establish that the files were built from that tree, or provide a signature.
The commit/tree name the clean source observed during export.

```sh
python3 -B ops/package_omarchy_joint.py "$tested_evidence" "$new_joint_capsule" \
  "$expected_commit" "$expected_tree" "$saved_tested_build_sha"
```

The receipt supplies the exact Joint capsule SHA and the checked build
manifest SHA; keep both independently. The immutable package contains eight
fixed managed build slots and four fixed synthetic input files: the quote
tape, scenario, policy and authored probability receipts. It includes no
helper, source, runtime, generated reports, scripts, secrets or recorded
market data. The two Snapshot assemblies are separate exact slots. The
original 2 MiB Replay, 3 MiB decoded and 5 MiB encoded ceilings still apply.
Identical inputs produce identical canonical package bytes. Export never
overwrites. An interrupted publish or failed receipt delivery can still
leave the destination present: inspect it, do not overwrite or trust a
self-calculated pin to retry.

## Open with the local runtime

Use the **separately trusted** `omarchy_paced_stream.py` helper from this
version of the project. Do not trust code supplied by the capsule or treat
an integrity hash as authentication. The recipient only needs that helper,
the capsule and both separately retained hashes, installed Python 3.11+
and .NET 10 runtime on Linux with procfs. No SDK, Git, build evidence,
or source checkout is needed. The optional desktop uses a local Wayland
display and GTK 3. The local OS, Python, runtime and native libraries
must still be trusted.

```sh
python3 -I trusted-omarchy_paced_stream.py open-joint "$received_joint_capsule" \
  "$saved_joint_capsule_sha" "$saved_tested_build_sha"
# Append --gtk only when you choose to open the four local read-only windows.
```

Headless is the default. The explicit `open-joint` command refuses the
other package kinds, and their open commands do not accept Joint. All
contents are verified before any native child. The same four native
producers used by the checkout command then regenerate and verify the
snapshot stream, quote receipt, clock receipt and same-run advisory evidence.
No bundled report or stored display output can substitute for those checks.

The nine headless observations show native quote lines 2, 3 and 7. When
the chart shows line 2, Detail shows authored 50/50/0% and a real fixture
0% Block. At line 3 the late forecast is withheld next to the fixture
100% Pass (buy reserved, not filled). At line 7 the chart starts a new
segment, the authored 33.3333/33.3334/33.3333% appear, and the earlier
working order prevents rule evaluation. Completion and disconnect clear
both displays; the retained paper state is explicitly last-known.
Local GTK pacing is for watching states change, not measured engine or
market latency. Close the last window to exit. Public stdout delivery may
be interrupted after an already verified prefix; only use output from
a successful exit.

To inspect each recorded cut manually, append `--review --gtk`. Without
`--gtk`, `--review` returns the five historical plans in a single JSON
document. Use a capsule exported from a tested build that includes this
mode and its matching trusted helper. There is no additional member,
wire format or kind; older helpers/builds do not support the new switch.
The ordinary paced launch is unchanged.

The tests delete the export origin, relocate only the trusted helper and
capsule, use an SDK-free runtime and compare native evidence with the existing
golden transcript. They also exercise the actual GTK/Cairo callbacks through
a test ABI. No real Omarchy machine, keyboard, compositor layout, provider,
market data, account or deployment has been tested.
