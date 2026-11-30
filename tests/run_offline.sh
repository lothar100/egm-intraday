#!/usr/bin/env bash
# Local SDK only. Optionally specify a new evidence directory outside this checkout.
set -euo pipefail
umask 077
export TZ=UTC LC_ALL=C DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
export DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE=1 DOTNET_CLI_USE_MSBUILD_SERVER=0 PYTHONDONTWRITEBYTECODE=1

if [[ $# -gt 1 || ${1:-} == --help ]]; then
    printf 'Usage: bash tests/run_offline.sh [new-evidence-directory]\n'
    [[ $# -le 1 ]] && exit 0
    exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
if [[ $# -eq 1 ]]; then
    parent=$(cd -- "$(dirname -- "$1")" && pwd -P)
    dest="$parent/$(basename -- "$1")"
    case "$dest" in "$root"|"$root"/*) echo 'Evidence must be outside the checkout.' >&2; exit 2;; esac
    if [[ -e "$dest" || -L "$dest" ]]; then
        printf 'Evidence destination already exists: %s\n' "$dest" >&2
        exit 1
    fi
else
    parent=$(cd -- "${TMPDIR:-/tmp}" && pwd -P)
    case "$parent" in "$root"|"$root"/*) echo 'Evidence must be outside the checkout.' >&2; exit 2;; esac
fi
cd -- "$root"
python3 -I -B -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
    { echo 'Select Python 3.11 or later first.' >&2; exit 2; }

# Resolve the same PATH executable the later native guard uses. Resolve
# a symlink to a good physical host, not symlinked files inside its runtime.
if ! dotnet_host=$(python3 -I -B - <<'PYTHON'
from pathlib import Path
import shutil
import sys

host = shutil.which("dotnet")
if host is None:
    sys.exit(1)
try:
    path = Path(host).resolve(strict=True)
except (OSError, RuntimeError):
    sys.exit(1)
if any(ord(c) < 32 or ord(c) == 127 for c in str(path)):
    sys.exit(1)
print(path)
PYTHON
); then
    echo 'Offline .NET preflight: put a physical local .NET 10 SDK dotnet host on PATH (not a shim). No build started.' >&2
    exit 2
fi
if ! python3 -I -B "$root/ops/paper_clocked_pilot.py" runtime-inventory "$dotnet_host" >/dev/null 2>&1; then
    printf 'Offline .NET preflight refused the selected host: %s\n' "$dotnet_host" >&2
    echo 'Use a physical .NET 10 SDK root with exactly one 10.x host/fxr and one 10.x shared/Microsoft.NETCore.App runtime. Their directories and payload files must not be symlinks.' >&2
    echo 'Select it for this command only: PATH="/your/physical/dotnet-root:$PATH" bash tests/run_offline.sh' >&2
    echo 'No build or evidence directory was started.' >&2
    exit 2
fi

# This local shell uses the validated physical executable. Subprocess guards
# keep their original PATH selection and independently reread the inventory.
dotnet() { command "$dotnet_host" "$@"; }
if [[ $# -eq 1 ]]; then
    mkdir -- "$dest"  # Still use exclusive mkdir in case the path changed.
else
    dest=$(mktemp -d "$parent/egm-offline.XXXXXXXX")
fi
printf 'Writing evidence in %s\n' "$dest"

export DOTNET_CLI_HOME="$dest/cli-home" NUGET_PACKAGES="$dest/packages"
export XDG_DATA_HOME="$dest/data" XDG_CONFIG_HOME="$dest/config" XDG_CACHE_HOME="$dest/cache" XDG_RUNTIME_DIR="$dest/run"
mkdir -m 700 -- "$XDG_RUNTIME_DIR" "$dest/empty-feed" "$dest/reports"
printf '%s\n' '<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>' > "$dest/NuGet.Config"
dotnet --version > "$dest/sdk-version.txt"
python3 --version > "$dest/python-version.txt"

d="$dest/reports"
exe=src/Egm.Replay/Egm.Replay.csproj
quality_project=src/Egm.ForecastQuality/Egm.ForecastQuality.csproj
flatten_project=src/Egm.FlattenEvidence/Egm.FlattenEvidence.csproj
owner_project=src/Egm.PaperOwnerEvidence/Egm.PaperOwnerEvidence.csproj
bar_variation_project=src/Egm.RollingBarVariation/Egm.RollingBarVariation.csproj
flow_drawdown_project=src/Egm.PaperFlowDrawdownEvidence/Egm.PaperFlowDrawdownEvidence.csproj
loss_project=src/Egm.PaperLossStopEvidence/Egm.PaperLossStopEvidence.csproj
protective_limit_project=src/Egm.PaperProtectiveLimitEvidence/Egm.PaperProtectiveLimitEvidence.csproj
time_project=src/Egm.PaperTimeStopEvidence/Egm.PaperTimeStopEvidence.csproj
session_project=src/Egm.PaperSessionBoundaryEvidence/Egm.PaperSessionBoundaryEvidence.csproj
portfolio_project=src/Egm.PortfolioCohortEvidence/Egm.PortfolioCohortEvidence.csproj
telemetry_project=src/Egm.PaperOrderTelemetryEvidence/Egm.PaperOrderTelemetryEvidence.csproj
submit_recovery_project=src/Egm.PaperSubmitRecoveryEvidence/Egm.PaperSubmitRecoveryEvidence.csproj
entry_project=src/Egm.PaperAdvisoryEntryEvidence/Egm.PaperAdvisoryEntryEvidence.csproj
preview_project=src/Egm.Omarchy.Preview/Egm.Omarchy.Preview.csproj
suite=(
    verify_quotes verify_replay_technical verify_paper verify_cash_report verify_ledger verify_execution_amendments verify_protective_exit verify_linked_exit_history verify_replacement_history verify_submission_history verify_paper_submit_recovery verify_risk_rehearsal verify_risk_exposure_audit verify_account_reservation verify_native_paper_owner verify_native_replacement_overlap verify_account_equity verify_native_flow_drawdown verify_account_continuity verify_synthetic_account_entry_gate verify_synthetic_entry_sizing verify_reservation_preflight verify_marked_opening verify_portfolio_exposure verify_portfolio_scenario_cap verify_portfolio_cohorts
    verify_quote_tokens verify_native_quote_precision verify_risk_restart verify_drain verify_strategy_study verify_strategy_cost_sensitivity verify_strategy_entry_latency verify_strategy_exit_audit verify_strategy_matched verify_block_omission verify_strategy_selector verify_probability_receipt verify_fixture_lookup verify_advisory_observation verify_event_window verify_synthetic_bar_availability verify_native_bar_variation verify_native_quote_bar_entry verify_synthetic_benchmark_context verify_synthetic_advisory_budget verify_synthetic_paper_cost_basis verify_synthetic_paper_campaign verify_trading_status verify_command_evidence verify_command_loss verify_split_audit verify_context_paper verify_research_look verify_matched_quantity verify_adaptive_envelope verify_barrier_labels verify_synthetic_brier verify_synthetic_forecast_quality
    verify_evaluation_packet verify_strategy_batch verify_strategy_lifecycle verify_paper_strategy_browser verify_paper_evaluation_queue verify_paper_active_roster verify_synthetic_release verify_sealed_strategy_holdout
    verify_capture_readiness verify_reconnect
    verify_snapshot_bridge
    verify_incremental_engine verify_retained_handoff verify_retained_artifact
    verify_engine_checkpoint verify_exact_age_restart verify_checkpoint_timing verify_partial_fill_loss verify_synthetic_fenced_paper verify_synthetic_paper_controls verify_synthetic_flatten_evidence verify_synthetic_paper_marked_loss verify_synthetic_paper_marked_loss_restart verify_native_protective_limit verify_synthetic_paper_holding_time verify_synthetic_paper_session_boundary verify_synthetic_ordered_advisory verify_synthetic_paper_match verify_synthetic_shared_budget verify_paper_operational_envelope verify_paper_clocked_pilot
    verify_dot_publication_crash
    verify_portable_checkpoint
    verify_omarchy_preview
    verify_archived_paper_recap
    verify_archived_paper_windows
    verify_paper_archive_record
    verify_whole_paper_archive verify_paper_archive_compare
    verify_snapshot_pipe
    verify_snapshot_resume_pipe
    verify_observer_detach
    verify_dot_restart_view
    verify_native_projection
    verify_jev_playback
    verify_recorded_forecast verify_same_run_paper verify_same_run_paper_playback verify_ordered_advisory_view
    verify_omarchy_demo verify_omarchy_paced_stream verify_portable_omarchy_demo verify_portable_omarchy_suite verify_explorer_history verify_joint_paper_operator verify_joint_manual_review verify_omarchy_readable_joint verify_omarchy_palette_file verify_portable_omarchy_joint
    verify_quote_recording_preparation
    verify_quote_recording_observations
    verify_recorded_preflight
    verify_recorded_protection
    verify_paper_unit_cap
    verify_recorded_quote_chart
    verify_recorded_quote_clock verify_recorded_watchlist
    verify_archived_quote_chart
    verify_native_stream
    verify_native_reattach
    verify_native_reattach_gtk verify_current_stream_advisory verify_paper_order_telemetry verify_sequenced_paper_control
    verify_native_restart
    verify_latest_snapshot
    verify_persisted_transition
    verify_saved_transition_opener
    verify_mbp1_handoff
    verify_robinhood_quote_fixture
    verify_robinhood_quote_probe
    verify_robinhood_quote_pilot
    verify_omarchy_paper_launcher
    verify_paper_hour
    verify_offline_focus
)
for source in tests/verify_*.py; do
    name=${source##*/}; name=${name%.py}
    matched=false
    for tester in "${suite[@]}"; do
        [[ "$name" == "$tester" ]] && matched=true
    done
    if [[ "$matched" == false ]]; then
        echo "Unregistered offline suite: $source" >&2
        exit 1
    fi
done

dotnet restore "$exe" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/restore.log"
dotnet build "$exe" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -p:UseSharedCompilation=false | tee "$dest/build.log"
dll="$dest/build/bin/Egm.Replay/release/Egm.Replay.dll"
# Research is a separate executable/output directory. Reuse the exact build, not a second Replay implementation.
dotnet restore "$quality_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/quality-restore.log"
dotnet build "$quality_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/quality-build.log"
quality="$dest/build/bin/Egm.ForecastQuality/release/Egm.ForecastQuality.dll"
cmp -- "$dll" "$(dirname -- "$quality")/Egm.Replay.dll"

# The closed control rehearsal is not a normal Replay mode or a portable member.
dotnet restore "$flatten_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/flatten-restore.log"
dotnet build "$flatten_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/flatten-build.log"
flatten="$dest/build/bin/Egm.FlattenEvidence/release/Egm.FlattenEvidence.dll"
cmp -- "$dll" "$(dirname -- "$flatten")/Egm.Replay.dll"
# The marked-loss fixture also stays out of the ordinary Replay and portable profiles.
dotnet restore "$loss_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/loss-restore.log"
dotnet build "$loss_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/loss-build.log"
loss="$dest/build/bin/Egm.PaperLossStopEvidence/release/Egm.PaperLossStopEvidence.dll"
cmp -- "$dll" "$(dirname -- "$loss")/Egm.Replay.dll"
# The holding-time fixture is a separate opt-in Release executable.
dotnet restore "$time_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/time-stop-restore.log"
dotnet build "$time_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/time-stop-build.log"
time_stop="$dest/build/bin/Egm.PaperTimeStopEvidence/release/Egm.PaperTimeStopEvidence.dll"
cmp -- "$dll" "$(dirname -- "$time_stop")/Egm.Replay.dll"
# The calendar rehearsal is a separate opt-in Release executable.
dotnet restore "$session_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/session-boundary-restore.log"
dotnet build "$session_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/session-boundary-build.log"
session_boundary="$dest/build/bin/Egm.PaperSessionBoundaryEvidence/release/Egm.PaperSessionBoundaryEvidence.dll"
cmp -- "$dll" "$(dirname -- "$session_boundary")/Egm.Replay.dll"
# The multi-symbol reservation fold consumes typed proofs from the same Replay.
dotnet restore "$portfolio_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/portfolio-cohorts-restore.log"
dotnet build "$portfolio_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/portfolio-cohorts-build.log"
portfolio_cohorts="$dest/build/bin/Egm.PortfolioCohortEvidence/release/Egm.PortfolioCohortEvidence.dll"
cmp -- "$dll" "$(dirname -- "$portfolio_cohorts")/Egm.Replay.dll"
# Sealed telemetry binds the same native authority without changing the old wire.
dotnet restore "$telemetry_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/order-telemetry-restore.log"
dotnet build "$telemetry_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/order-telemetry-build.log"
paper_telemetry="$dest/build/bin/Egm.PaperOrderTelemetryEvidence/release/Egm.PaperOrderTelemetryEvidence.dll"
cmp -- "$dll" "$(dirname -- "$paper_telemetry")/Egm.Replay.dll"
# The lost acknowledgment rehearsal uses a separate closed authority process.
dotnet restore "$submit_recovery_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/paper-submit-recovery-restore.log"
dotnet build "$submit_recovery_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/paper-submit-recovery-build.log"
submit_recovery="$dest/build/bin/Egm.PaperSubmitRecoveryEvidence/release/Egm.PaperSubmitRecoveryEvidence.dll"
cmp -- "$dll" "$(dirname -- "$submit_recovery")/Egm.Replay.dll"
# Native quote-triggered protective limit rehearses a separate finite fixture.
dotnet restore "$protective_limit_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/protective-limit-restore.log"
dotnet build "$protective_limit_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/protective-limit-build.log"
protective_limit="$dest/build/bin/Egm.PaperProtectiveLimitEvidence/release/Egm.PaperProtectiveLimitEvidence.dll"
cmp -- "$dll" "$(dirname -- "$protective_limit")/Egm.Replay.dll"
# The opt-in attribution controller calls native Apply; old Replay never uses it.
dotnet restore "$owner_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/paper-owner-restore.log"
dotnet build "$owner_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/paper-owner-build.log"
paper_owner="$dest/build/bin/Egm.PaperOwnerEvidence/release/Egm.PaperOwnerEvidence.dll"
cmp -- "$dll" "$(dirname -- "$paper_owner")/Egm.Replay.dll"
# Rolling variation consumes the old verified typed bar visibility fold.
dotnet restore "$bar_variation_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/bar-variation-restore.log"
dotnet build "$bar_variation_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/bar-variation-build.log"
bar_variation="$dest/build/bin/Egm.RollingBarVariation/release/Egm.RollingBarVariation.dll"
cmp -- "$dll" "$(dirname -- "$bar_variation")/Egm.Replay.dll"
# The evidence-only drawdown folds the same native fills without changing Replay modes.
dotnet restore "$flow_drawdown_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/flow-drawdown-restore.log"
dotnet build "$flow_drawdown_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/flow-drawdown-build.log"
flow_drawdown="$dest/build/bin/Egm.PaperFlowDrawdownEvidence/release/Egm.PaperFlowDrawdownEvidence.dll"
cmp -- "$dll" "$(dirname -- "$flow_drawdown")/Egm.Replay.dll"
# Ordered decisions are an opt-in assay, outside the ordinary Replay or demos.
dotnet restore "$entry_project" --artifacts-path "$dest/build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/ordered-entry-restore.log"
dotnet build "$entry_project" --configuration Release --no-restore --artifacts-path "$dest/build" \
    --warnaserror -m:1 -nr:false -p:UseSharedCompilation=false -p:BuildProjectReferences=false | tee "$dest/ordered-entry-build.log"
entry="$dest/build/bin/Egm.PaperAdvisoryEntryEvidence/release/Egm.PaperAdvisoryEntryEvidence.dll"
cmp -- "$dll" "$(dirname -- "$entry")/Egm.Replay.dll"
dotnet restore "$preview_project" --artifacts-path "$dest/preview-build" --configfile "$dest/NuGet.Config" \
    --source "$dest/empty-feed" -p:NuGetAudit=false | tee "$dest/preview-restore.log"
dotnet build "$preview_project" --configuration Release --no-restore --artifacts-path "$dest/preview-build" \
    --warnaserror -p:UseSharedCompilation=false | tee "$dest/preview-build.log"
preview="$dest/preview-build/bin/Egm.Omarchy.Preview/release/Egm.Omarchy.Preview.dll"
# The offline demo can later stage these same tested build bytes without rebuilding.
(
    cd -- "$dest"
    sha256sum -- build/bin/Egm.Replay/release/{Egm.Replay.dll,Egm.Replay.deps.json,Egm.Replay.runtimeconfig.json,Egm.Snapshot.dll} \
        preview-build/bin/Egm.Omarchy.Preview/release/{Egm.Omarchy.Preview.dll,Egm.Omarchy.Preview.deps.json,Egm.Omarchy.Preview.runtimeconfig.json,Egm.Snapshot.dll}
) > "$dest/demo-build.sha256"
(
    cd -- "$dest"
    sha256sum -- build/bin/Egm.PaperOrderTelemetryEvidence/release/{Egm.PaperOrderTelemetryEvidence.dll,Egm.PaperOrderTelemetryEvidence.deps.json,Egm.PaperOrderTelemetryEvidence.runtimeconfig.json,Egm.Replay.dll,Egm.Snapshot.dll} \
        preview-build/bin/Egm.Omarchy.Preview/release/{Egm.Omarchy.Preview.dll,Egm.Omarchy.Preview.deps.json,Egm.Omarchy.Preview.runtimeconfig.json,Egm.Snapshot.dll}
) > "$dest/paper-hour-build.sha256"
python3 -I ops/offline_focus.py build-list "$dest/build" > "$dest/focus-build.sha256"
quotes=fixtures/synthetic-quotes.jsonl
paper=fixtures/synthetic-paper-scenario.json
risk=fixtures/synthetic-risk-scenario.json
policy=fixtures/synthetic-risk-policy.json
dotnet "$dll" "$quotes" --max-quote-age-ms 250 > "$d/utc.jsonl"
TZ=America/New_York dotnet "$dll" "$quotes" --max-quote-age-ms 250 > "$d/new-york.jsonl"
dotnet "$dll" paper "$quotes" --scenario "$paper" --max-quote-age-ms 250 > "$d/paper.jsonl"
dotnet "$dll" cash-report "$d/paper.jsonl" > "$d/cash.json"
dotnet "$dll" verify-ledger "$quotes" --scenario "$paper" --ledger "$d/paper.jsonl" --max-quote-age-ms 250 > "$d/ledger-receipt.json"
dotnet "$dll" risk-rehearsal "$quotes" --scenario "$risk" --policy "$policy" --max-quote-age-ms 250 > "$d/risk.jsonl"
dotnet "$dll" drain-rehearsal "$quotes" --scenario "$risk" --policy "$policy" --after-actions 3 --max-quote-age-ms 250 > "$d/drain.jsonl"
dotnet "$dll" strategy-study fixtures/synthetic-strategy-study-v1.json > "$d/strategy.json"
dotnet "$dll" capture-readiness fixtures/synthetic-capture-v1.json --max-quote-age-ms 250 > "$d/capture.json"
dotnet "$dll" capture-readiness fixtures/synthetic-capture-missing-receipt-v1.json --max-quote-age-ms 250 > "$d/missing-receipt.json"
dotnet "$dll" reconnect-rehearsal fixtures/synthetic-reconnect-before-v1.json fixtures/synthetic-reconnect-after-v1.json \
    --boundary-at-utc 2026-01-05T14:30:01Z --max-quote-age-ms 250 > "$d/reconnect.json"
dotnet "$dll" snapshot-rehearsal "$quotes" --scenario "$risk" --policy "$policy" --max-quote-age-ms 250 > "$d/snapshot.json"
dotnet "$dll" engine-rehearsal "$quotes" --scenario "$risk" --policy "$policy" --max-quote-age-ms 250 > "$d/incremental.json"
dotnet "$dll" engine-checkpoint "$quotes" --scenario "$risk" --policy "$policy" --after-actions 4 \
    --max-quote-age-ms 250 > "$d/engine-checkpoint.json"
dotnet "$dll" engine-inspect-checkpoint "$quotes" --scenario "$risk" --policy "$policy" \
    --checkpoint "$d/engine-checkpoint.json" --max-quote-age-ms 250 > "$d/engine-checkpoint-inspection.json"
dotnet "$dll" engine-resume "$quotes" --scenario "$risk" --policy "$policy" --checkpoint "$d/engine-checkpoint.json" \
    --restart-epoch incremental-restored-epoch --max-quote-age-ms 250 > "$d/engine-resume.json"
mkdir -- "$dest/quote-cases"
ln -s -- "$d/utc.jsonl" "$dest/quote-cases/utc.jsonl"
ln -s -- "$d/new-york.jsonl" "$dest/quote-cases/new-york.jsonl"
for tester in "${suite[@]}"; do
    printf '\n== %s ==\n' "$tester"
    case "$tester" in
        verify_quotes) python3 "tests/$tester.py" "$dll" "$dest/quote-cases";;
        verify_replay_technical) python3 "tests/$tester.py" "$dll" "$d";;
        verify_native_quote_precision) python3 "tests/$tester.py" "$dll" "$d/native-quote-precision.json";;
        verify_paper) python3 "tests/$tester.py" "$dll" "$d/paper.jsonl";;
        verify_execution_amendments|verify_protective_exit|verify_linked_exit_history|verify_replacement_history|verify_submission_history|verify_risk_exposure_audit|verify_account_reservation|verify_account_equity|verify_account_continuity|verify_reservation_preflight|verify_strategy_exit_audit|verify_strategy_matched|verify_strategy_selector|verify_probability_receipt|verify_fixture_lookup|verify_event_window|verify_trading_status|verify_command_evidence|verify_split_audit|verify_context_paper|verify_research_look|verify_matched_quantity|verify_adaptive_envelope|verify_barrier_labels|verify_synthetic_brier|verify_evaluation_packet|verify_strategy_batch|verify_strategy_lifecycle) python3 "tests/$tester.py" "$dll" "$d";;
        verify_synthetic_forecast_quality) python3 "tests/$tester.py" "$quality" "$dll" "$d/synthetic-forecast-quality.json";;
        verify_command_loss) python3 "tests/$tester.py" "$dll" "$d";;
        verify_strategy_cost_sensitivity) python3 "tests/$tester.py" "$dll" "$d/strategy-cost-sensitivity.json";;
        verify_strategy_entry_latency) python3 "tests/$tester.py" "$dll" "$d/strategy-entry-latency.json";;
        verify_native_quote_bar_entry) python3 "tests/$tester.py" "$bar_variation" "$dll" "$d/native-quote-bar-entry.json";;
        verify_native_bar_variation) python3 "tests/$tester.py" "$bar_variation" "$dll" "$d/native-bar-variation.json";;
        verify_synthetic_bar_availability) python3 "tests/$tester.py" "$dll" "$d/synthetic-bar-availability.json";;
        verify_synthetic_benchmark_context) python3 "tests/$tester.py" "$dll" "$d/synthetic-benchmark-context.json";;
        verify_synthetic_advisory_budget) python3 "tests/$tester.py" "$dll" "$d/synthetic-advisory-budget-one.json";;
        verify_synthetic_paper_cost_basis) python3 "tests/$tester.py" "$dll" "$d/synthetic-paper-cost-basis.json";;
        verify_synthetic_paper_campaign) python3 "tests/$tester.py" "$dll" "$d/synthetic-paper-campaign.json";;
        verify_portfolio_scenario_cap) python3 "tests/$tester.py" "$dll" "$d/portfolio-scenario-cap.json";;
        verify_portfolio_cohorts) python3 "tests/$tester.py" "$portfolio_cohorts" "$dll" "$d/portfolio-cohorts.json";;
        verify_portfolio_exposure) python3 "tests/$tester.py" "$dll" "$d/portfolio-exposure.json";;
        verify_block_omission) python3 "tests/$tester.py" "$dll" "$d";;
        verify_retained_handoff) python3 "tests/$tester.py" "$dll" "$d";;
        verify_retained_artifact) python3 "tests/$tester.py" "$dll" "$d";;
        verify_partial_fill_loss) python3 "tests/$tester.py" "$dll" "$d";;
        verify_native_paper_owner) python3 "tests/$tester.py" "$paper_owner" "$dll" "$d/native-paper-owner.json";;
        verify_native_replacement_overlap) python3 "tests/$tester.py" "$paper_owner" "$dll" "$d/native-replacement-overlap.json";;
        verify_native_flow_drawdown) python3 "tests/$tester.py" "$flow_drawdown" "$dll" "$d/native-flow-drawdown.json";;
        verify_paper_submit_recovery) python3 "tests/$tester.py" "$dll" "$submit_recovery" "$d/lost-paper-submit.json";;
        verify_synthetic_fenced_paper) python3 "tests/$tester.py" "$dll" "$d/synthetic-fenced-paper.jsonl";;
        verify_synthetic_paper_controls) python3 "tests/$tester.py" "$dll" "$d/synthetic-paper-controls.json";;
        verify_synthetic_flatten_evidence) python3 "tests/$tester.py" "$flatten" "$dll" "$d/synthetic-flatten-evidence.json";;
        verify_synthetic_paper_marked_loss) python3 "tests/$tester.py" "$loss" "$dll" "$d/synthetic-paper-marked-loss.json";;
        verify_synthetic_paper_marked_loss_restart) python3 "tests/$tester.py" "$loss" "$d/synthetic-paper-marked-loss-continuation.json";;
        verify_native_protective_limit) python3 "tests/$tester.py" "$protective_limit" "$dll" "$d/native-protective-limit.json";;
        verify_synthetic_paper_holding_time) python3 "tests/$tester.py" "$time_stop" "$dll" "$d/synthetic-paper-holding-time-stop.json";;
        verify_synthetic_paper_session_boundary) python3 "tests/$tester.py" "$session_boundary" "$dll" "$d/synthetic-paper-session-boundary.json";;
        verify_synthetic_ordered_advisory) python3 "tests/$tester.py" "$entry" "$dll" "$d/synthetic-paper-ordered-advisory.json";;
        verify_synthetic_paper_match) python3 "tests/$tester.py" "$dll" "$d/synthetic-paper-match.json";;
        verify_synthetic_shared_budget) python3 "tests/$tester.py" "$dll" "$d/synthetic-shared-budget.json";;
        verify_paper_operational_envelope) python3 "tests/$tester.py" "$(dirname -- "$dll")" "$d/paper-operational-envelope.json";;
        verify_paper_clocked_pilot)
            python3 tests/runtime_preflight_guard.py
            python3 "tests/$tester.py" "$(dirname -- "$dll")" "$d/paper-clocked-pilot.json"
            python3 tests/paper_witnessed_pilot_guard.py "$(dirname -- "$dll")" "$d/paper-witnessed-pilot.json"
            ;;
        verify_paper_active_roster) python3 "tests/$tester.py" "$(dirname -- "$dll")" "$d/paper-active-roster.json";;
        verify_synthetic_release) python3 "tests/$tester.py" "$d";;
        verify_sealed_strategy_holdout) python3 "tests/$tester.py" "$(dirname -- "$dll")" "$d/sealed-strategy-holdout.json";;
        verify_dot_publication_crash|verify_portable_checkpoint) python3 "tests/$tester.py" "$dll" "$d";;
        verify_omarchy_preview) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-preview.json";;
        verify_archived_paper_recap) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_archived_paper_windows) python3 "tests/$tester.py" "$dll" "$preview" "$d" --keep;;
        verify_paper_archive_record) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_whole_paper_archive|verify_paper_archive_compare) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_snapshot_pipe) python3 "tests/$tester.py" "$dll" "$preview" "$d/snapshot-pipe.json";;
        verify_snapshot_resume_pipe) python3 "tests/$tester.py" "$dll" "$preview" "$d/snapshot-resume-pipe.json";;
        verify_observer_detach) python3 "tests/$tester.py" "$dll" "$preview" "$d/observer-detach.json";;
        verify_dot_restart_view) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_native_projection) python3 "tests/$tester.py" "$preview" "$d/omarchy-trace.json" \
            "$d/omarchy-native-plan.json" "$dest/gtk-symbols.json";;
        verify_jev_playback) python3 "tests/$tester.py" "$preview" "$d/omarchy-trace.json" "$d/jev-playback.json";;
        verify_same_run_paper) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_same_run_paper_playback) python3 "tests/$tester.py" "$preview" "$d";;
        verify_ordered_advisory_view) python3 "tests/$tester.py" "$preview" "$d/synthetic-paper-ordered-advisory.json" "$d/ordered-advisory-view.json";;
        verify_recorded_forecast|verify_recorded_preflight|verify_recorded_protection) python3 "tests/$tester.py" "$dll" "$preview" "$d";;
        verify_omarchy_demo) python3 "tests/$tester.py" "$dest" "$d";;
        verify_omarchy_paced_stream|verify_portable_omarchy_demo|verify_portable_omarchy_suite|verify_explorer_history) python3 "tests/$tester.py" "$dest";;
        verify_joint_manual_review) python3 "tests/$tester.py" "$dest" "$d/omarchy-joint-review.json";;
        verify_omarchy_readable_joint) python3 "tests/$tester.py" "$dest" "$d/omarchy-readable-joint.json";;
        verify_omarchy_palette_file) python3 "tests/$tester.py" "$dest" "$d/omarchy-palette-file.json";;
        verify_joint_paper_operator) python3 "tests/$tester.py" "$dest" "$d/omarchy-joint-paper.jsonl";;
        verify_portable_omarchy_joint) python3 "tests/$tester.py" "$dest" "$d/omarchy-portable-joint.jsonl";;
        verify_quote_recording_preparation|verify_quote_recording_observations) python3 "tests/$tester.py";;
        verify_paper_unit_cap) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-trace.json" "$d";;
        verify_recorded_quote_chart) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-trace.json" "$d";;
        verify_recorded_quote_clock) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-trace.json";;
        verify_recorded_watchlist) python3 "tests/$tester.py" "$dll" "$preview" "$d/recorded-watchlist.json";;
        verify_archived_quote_chart) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-trace.json" "$d/archived-quote-chart.json";;
        verify_native_stream) python3 "tests/$tester.py" "$dll" "$preview" "$d/native-stream.json";;
        verify_native_reattach) python3 "tests/$tester.py" "$dll" "$preview" "$d/native-reattach.json";;
        verify_current_stream_advisory) python3 "tests/$tester.py" "$dll" "$preview" "$d/synthetic-same-run-paper.json";;
        verify_paper_order_telemetry) python3 "tests/$tester.py" "$paper_telemetry" "$dll" "$preview" "$d/paper-order-telemetry.json";;
        verify_synthetic_entry_sizing) python3 "tests/$tester.py" "$paper_telemetry" "$dll" "$d/synthetic-entry-sizing.json";;
        verify_synthetic_account_entry_gate) python3 "tests/$tester.py" "$paper_telemetry" "$dll" "$d/synthetic-account-entry-gate.json";;
        verify_sequenced_paper_control) python3 "tests/$tester.py" "$paper_telemetry" "$dll" "$d/paper-control-observations.json";;
        verify_native_reattach_gtk) python3 "tests/$tester.py" "$dll" "$preview";;
        verify_native_restart) python3 "tests/$tester.py" "$dll" "$preview" "$d/native-restart.json";;
        verify_latest_snapshot) python3 "tests/$tester.py" "$dll" "$preview" "$d/latest-snapshot.json";;
        verify_persisted_transition) python3 "tests/$tester.py" "$dll" "$preview" "$d/persisted-transition.json";;
        verify_saved_transition_opener) python3 "tests/$tester.py" "$dll" "$preview" "$d/omarchy-trace.json" "$d" "$d/saved-transition-opener.json";;
        verify_mbp1_handoff) python3 "tests/$tester.py" "$d/mbp1-handoff-diagnostic.json";;
        verify_robinhood_quote_fixture) python3 "tests/$tester.py" "$d";;
        verify_robinhood_quote_probe) python3 "tests/$tester.py" "$d";;
        verify_robinhood_quote_pilot) python3 "tests/$tester.py" "$d";;
        verify_omarchy_paper_launcher) python3 "tests/$tester.py" "$dest" "$d/omarchy-paper-launcher.json";;
        verify_paper_hour)
            python3 "tests/$tester.py" "$dest" "$d/paper-hour.json"
            python3 tests/strategy_timeline_guard.py "$dest" "$d/strategy-timeline.json"
            python3 tests/strategies_gtk_guard.py "$dest" "$d/strategy-timeline.json"
            python3 tests/strategy_notifications_guard.py "$dest" "$d/strategy-timeline.json" "$d/strategy-notifications.json"
            python3 tests/strategy_pnl_guard.py "$dest" "$d/strategy-timeline.json" "$d/strategy-notifications.json" "$d/strategy-pnl.jsonl"
            python3 tests/hour_owner_proof_guard.py "$dest" "$d/paper-hour-owners.jsonl"
            python3 tests/symbol_explorer_guard.py "$dest" "$d/symbol-explorer.json"
            ;;
        verify_offline_focus) python3 "tests/$tester.py" "$dest";;
        *) python3 "tests/$tester.py" "$dll";;
    esac
done | tee "$dest/suites.log"
(cd -- "$d" && sha256sum -- *.json *.jsonl) > "$dest/reports.sha256"
{
    cat -- "$dest/paper-hour-build.sha256"
    (cd -- "$dest" && sha256sum -- reports/symbol-explorer.json suites.log)
} > "$dest/paper-hour-explorer-build.sha256"
{
    cat -- "$dest/paper-hour-build.sha256"
    (cd -- "$dest" && sha256sum -- reports/strategy-timeline.json suites.log)
} > "$dest/strategies-timeline-build.sha256"
{
    cat -- "$dest/paper-hour-build.sha256"
    (cd -- "$dest" && sha256sum -- reports/strategy-timeline.json reports/strategy-notifications.json suites.log)
} > "$dest/strategies-notifications-build.sha256"
{
    cat -- "$dest/paper-hour-build.sha256"
    (cd -- "$dest" && sha256sum -- reports/strategy-timeline.json reports/strategy-notifications.json reports/strategy-pnl.jsonl suites.log)
} > "$dest/strategies-pnl-build.sha256"
{
    cat -- "$dest/paper-hour-build.sha256"
    (cd -- "$dest" && sha256sum -- reports/paper-hour-owners.jsonl suites.log)
} > "$dest/paper-hour-owners-build.sha256"
printf 'PASS: %d synthetic suites; no real-market, brokerage, service or desktop verification.\n' "${#suite[@]}" > "$dest/PASS.pending"
mv -- "$dest/PASS.pending" "$dest/PASS"
cat -- "$dest/PASS"
