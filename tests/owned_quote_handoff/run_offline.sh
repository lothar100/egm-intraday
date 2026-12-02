#!/bin/bash
set -euo pipefail
umask 077
export PATH=/usr/bin:/bin
needsha(){ test "$(sha256sum "$2" | cut -d' ' -f1)" = "$1"; }
[ "$#" = 3 ]
sdk="$1"; noip="$2"; out="$3"
self="$(realpath -e -- "$0")"
root="$(dirname "$(dirname "$(dirname "$self")")")"
owner="$root/tests/owned_quote_handoff"
python=/usr/bin/python3.13
[ "$self" = "$owner/run_offline.sh" ]
for p in "$sdk" "$noip" "$python";do
    [ "$p" = "$(realpath -e -- "$p")" ] && [ -f "$p" ] && [ ! -L "$p" ]
done
test "$out" = "$(realpath -m -- "$out")"
parent="$(dirname -- "$out")"
test "$parent" = "$(realpath -e -- "$parent")" && test -d "$parent"
case "$out/" in "$root/"*) exit 8;; esac
test ! -e "$out" && test ! -L "$out"
test -z "$(git -C "$root" status --porcelain --untracked-files=all)"
needsha 634efbf2414144d140d6f59d167342c8b3b53b4c34346ed786dd0470ddc9a3cb "$sdk"
needsha 889c603f0d17cb54060951bcf4c4f9b8c9ebd9e52b392c70209bbb9755d797d9 "$python"
needsha 6746128949151d13ede946157d2761a56d1ae505ea9a18142da73c8430bef842 "$noip"
sdkroot="$(dirname "$sdk")"
needsha d9b7427e6fc1b41c91057aaeabea61e7c629561e9474e803bd552e1c39b477c7 "$sdkroot/sdk/10.0.403/Roslyn/bincore/csc.dll"
needsha 843b66a2b33a570537c779283b27f7c1f3ff5394e5a72436bf181c885d4cdfff "$sdkroot/shared/Microsoft.NETCore.App/10.0.14/libcoreclr.so"
mkdir -- "$out"
mkdir -- "$out/home" "$out/tmp" "$out/nuget" "$out/legacy"
printf '%s\n' '<configuration><packageSources><clear /></packageSources></configuration>' >"$out/offline-nuget.config"
git -C "$root" rev-parse HEAD 'HEAD^{tree}' HEAD^ >"$out/source.git"
cat /proc/sys/kernel/random/boot_id >"$out/boot"
printf '%s\n' "$$" >"$out/runner.pid"
date -u +%FT%TZ >"$out/start"
for f in tests/owned_quote_handoff/{controlled_child.py,OwnedQuote.cs,OwnedQuoteHandoff.csproj,Program.cs,run_offline.sh} \
    ops/{_owned_quote_handoff.py,robinhood_quote_pilot.py,inspect_robinhood_quote_fixture.py} \
    src/Egm.ChartObservations/ObservedPriceSeries.cs tests/verify_robinhood_quote_pilot.py; do
    [ "$root/$f" = "$(realpath -e -- "$root/$f")" ] && [ -f "$root/$f" ] && [ ! -L "$root/$f" ]
    sha256sum "$root/$f" >>"$out/physical-source.sha256"
done
rc=0
env -i PATH=/usr/bin:/bin LANG=C LC_ALL=C TZ=UTC HOME="$out/home" DOTNET_CLI_HOME="$out/home" DOTNET_ROOT="$sdkroot" \
    DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1 DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 \
    NUGET_PACKAGES="$out/nuget" TMPDIR="$out/tmp" \
    /usr/bin/timeout --kill-after=3s 130s "$python" -I -B "$noip" /bin/bash --noprofile --norc -s -- "$root" "$sdk" "$out" "$python" \
    >"$out/owner.stdout" 2>"$out/owner.stderr" <<'INNER' || rc=$?
set -euo pipefail
root="$1"; sdk="$2"; out="$3"; python="$4"; owner="$root/tests/owned_quote_handoff"
phase(){
    local r=0 name="$1";shift
    "$@" >"$out/$name.stdout" 2>"$out/$name.stderr" || r=$?
    printf '%s\n' "$r" >"$out/$name.status"
    test "$r" = 0 && test ! -s "$out/$name.stderr"
}
cd "$root"
phase sdk "$sdk" --version
test "$(cat "$out/sdk.stdout")" = 10.0.403
phase restore "$sdk" restore "$owner/OwnedQuoteHandoff.csproj" --configfile "$out/offline-nuget.config" --artifacts-path "$out/artifacts"
phase build "$sdk" build "$owner/OwnedQuoteHandoff.csproj" -c Release --no-restore --artifacts-path "$out/artifacts"
run="$out/artifacts/bin/OwnedQuoteHandoff/release"
for f in OwnedQuoteHandoff.dll OwnedQuoteHandoff.runtimeconfig.json OwnedQuoteHandoff.deps.json;do
    test "$run/$f" = "$(realpath -e -- "$run/$f")" && test -f "$run/$f" && test ! -L "$run/$f"
    sha256sum "$run/$f" >>"$out/physical-runtime.sha256"
done
# No product assembly can be inherited by the test executable.
test "$(find "$run" -maxdepth 1 -name '*.dll' -type f -printf '%f\n')" = OwnedQuoteHandoff.dll
sha256sum --quiet --strict -c "$out/physical-source.sha256"
sha256sum --quiet --strict -c "$out/physical-runtime.sha256"
readhash(){ sha256sum "$1" | cut -d' ' -f1; }
phase handoff "$sdk" "$run/OwnedQuoteHandoff.dll" "$root" \
    "$(readhash "$owner/controlled_child.py")" "$(readhash "$root/ops/_owned_quote_handoff.py")" \
    "$(readhash "$root/ops/robinhood_quote_pilot.py")" "$(readhash "$root/ops/inspect_robinhood_quote_fixture.py")"
phase legacy "$python" -I -B "$root/tests/verify_robinhood_quote_pilot.py" "$out/legacy"
test "$(readhash "$out/legacy/robinhood-quote-pilot-contract.json")" = 0d588627ae48be5977638f5a46816c95d6f42cc9b9c398b44803e8a78ec9a99d
test -z "$(git -C "$root" status --porcelain --untracked-files=all)"
INNER
printf '%s\n' "$rc" >"$out/owner.status"
date -u +%FT%TZ >"$out/end"
test "$rc" = 0 && test ! -s "$out/owner.stdout" && test ! -s "$out/owner.stderr"
