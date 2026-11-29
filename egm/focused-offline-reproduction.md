# Reproduce one passed synthetic fixture without a rebuild

The complete [offline guard](acceptance-runbook.md) still runs the full suite
with the SDK. After that run, this separate option reruns one small native
fixture from the retained managed release. It does not re-run the guard,
select arbitrary commands, install a runtime, or substitute for a new full
run on changed source.

| Fixed recipe | Reproduced native report |
| --- | --- |
| `bar-variation` | The 52/4 three-return window from the sealed [bar tape](synthetic-rolling-bar-variation.md) |
| `quote-bar-entry` | The ordered [quote/bar entry](synthetic-quote-bar-entry.md) with the native reservation, not a fill |
| `owner-sells` | The [owner-scoped reduction](synthetic-paper-owner.md), including real fixture callbacks |
| `all` | Those three in the order above, checked before success is reported |

## Seal a completed run once

Keep the successful run's `focus-build.sha256` and `reports.sha256` digests
separately from the directory, together with the reviewed source commit
and tree. Capture those values in the trusted run workflow; do not first
derive them from a copy whose integrity is in question. Use trusted local
helper code (the repository's `ops` files), Python 3.11+, and a private new
seal path outside the checkout and retained evidence.

```sh
python3 -I "$repo/ops/offline_focus.py" seal "$evidence" "$fixtures" \
  "$build_pin" "$reports_pin" "$source_commit" "$source_tree" "$new_seal"
```

The evidence directory must contain its ordinary `PASS` marker and both
inventories. Sealing validates the three fixed report entries and the
actual report bytes, the 8 fixed build slots referenced by the focused
inventory, the matching Replay and Snapshot copies in each original
sibling build, and 8 frozen fixture files. It never runs a child, changes
the source evidence, or replaces an existing seal. Use ordinary local input and destination
directories whose parents stay in place. Linked parents and changes
detected before publication are refused. This is not protection against
an adversary who can reparent or mount directories in the same account.
If interrupted after the exclusive publication link, a complete seal
may already exist; no retry overwrites it. Keep the returned
`evidenceSealSha256` independently. The commit and tree are declarations
from that trusted workflow, not proof of how someone built the executable.
The inventory pins and marker cannot prove the full guard ran or passed.
The ordinary `sha256sum` check verifies just the rows it is given; focused
sealing additionally refuses omission of any of its three fixed reports.

## Run a single fixture or the focused group

Use the already installed, trusted x86-64 Linux .NET 10 runtime and its
absolute host path named `dotnet`, with procfs available. Keep its verified
host digest separately. The host installation and Python code are trusted;
the host digest does not attest to its entire runtime or the system. Supply
the original build-list pin as well as the retained seal pin. A newly
hashed seal cannot replace the original build inventory.

```sh
python3 -I "$repo/ops/offline_focus.py" run all "$seal" "$seal_pin" \
  "$build_pin" "$evidence/build" "$fixtures" "$dotnet_host" "$host_pin"

python3 -I "$repo/ops/offline_focus.py" run quote-bar-entry "$seal" "$seal_pin" \
  "$build_pin" "$evidence/build" "$fixtures" "$dotnet_host" "$host_pin" --raw
```

The default JSON receipt identifies only the recipes actually reproduced;
`--raw` returns one exact verified native report including its final newline.
You can copy just the eight paths in `focus-build.sha256` relative to the
`build` directory, the eight named fixture files, and the seal into a private
location. The runtime-side CLI does not need the original reports, a
source checkout (other than the trusted helper code), Git, build tools,
or the sibling copies of the shared assemblies. No archive, distribution
or new portable Omarchy format is involved.

All selected input files and build slots are captured and verified before
the first selected process. Private staging uses those captures, not
later reads from the original names. The process arguments and environment
are fixed, and each direct child has bounded time and output. Failure
does not publish a successful receipt or a native prefix. If a receiver is
interrupted during delivery of already validated output, it may receive
partial bytes and the command exits nonzero. Treat only successful complete
output as valid. This remains finite, offline synthetic paper evidence,
not a full-suite pass report, model/provider validation, or trading or
deployment permission.
