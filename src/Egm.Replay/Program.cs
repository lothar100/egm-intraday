using Egm.Snapshot;
using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

const string usage = "Usage: Egm.Replay <quotes.jsonl> --max-quote-age-ms <positive integer>";
const string paperUsage = "Usage: Egm.Replay paper <quotes.jsonl> --scenario <scenario.json> --max-quote-age-ms <positive integer>";

const string verifyUsage = "Usage: Egm.Replay verify-ledger <quotes.jsonl> --scenario <scenario.json> --ledger <ledger.jsonl> --max-quote-age-ms <positive integer>";
const string recapUsage = "Usage: Egm.Replay paper-recap <quotes.jsonl> --scenario <scenario.json> --ledger <ledger.jsonl> --max-quote-age-ms <positive integer>";

const string unitCapUsage = "Usage: Egm.Replay paper-unit-cap-receipt <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive integer>";
const string riskUsage = "Usage: Egm.Replay risk-rehearsal <quotes.jsonl> --scenario <scenario.json> --policy <policy.json> --max-quote-age-ms <positive integer>";
const string exposureAuditUsage = "Usage: Egm.Replay risk-exposure-audit <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive integer>";
const string checkpointUsage = "Usage: Egm.Replay risk-checkpoint <quotes> --scenario <scenario> --policy <policy> --prefix <retained.jsonl> --max-quote-age-ms <positive integer>";
const string resumeUsage = "Usage: Egm.Replay risk-resume <quotes> --scenario <scenario> --policy <policy> --prefix <retained.jsonl> --checkpoint <receipt.json> --max-quote-age-ms <positive integer>";
const string drainUsage = "Usage: Egm.Replay drain-rehearsal <quotes> --scenario <scenario> --policy <policy> --after-actions <nonnegative integer> --max-quote-age-ms <positive integer>";
const string studyUsage = "Usage: Egm.Replay strategy-study <synthetic-session-manifest.json>";
const string exitAuditUsage = "Usage: Egm.Replay strategy-exit-audit <synthetic-session-manifest.json>";
const string selectorUsage = "Usage: Egm.Replay strategy-selector-report <synthetic-session-manifest.json>";
const string matchedUsage = "Usage: Egm.Replay strategy-matched-report <synthetic-session-manifest.json>";
const string captureUsage = "Usage: Egm.Replay capture-readiness <local-capture.json> --max-quote-age-ms <positive integer>";
const string reconnectUsage = "Usage: Egm.Replay reconnect-rehearsal <pre.json> <post.json> --boundary-at-utc <UTC> --max-quote-age-ms <positive integer>";
const string snapshotUsage = "Usage: Egm.Replay snapshot-rehearsal <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive integer>";
const string engineUsage = "Usage: Egm.Replay engine-rehearsal <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive integer>";
const string engineCheckpointUsage = "Usage: Egm.Replay engine-checkpoint <quotes> --scenario <scenario> --policy <policy> --after-actions <nonnegative integer> --max-quote-age-ms <positive integer>";
const string engineInspectUsage = "Usage: Egm.Replay engine-inspect-checkpoint <quotes> --scenario <scenario> --policy <policy> --checkpoint <receipt.json> --max-quote-age-ms <positive integer>";
const string engineResumeUsage = "Usage: Egm.Replay engine-resume <quotes> --scenario <scenario> --policy <policy> --checkpoint <receipt.json> --restart-epoch <id> --max-quote-age-ms <positive integer>";
const string pipeUsage = "Usage: Egm.Replay snapshot-pipe <quotes> --scenario <scenario> --policy <policy> --max-quote-age-ms <positive integer>";
const string resumePipeUsage = "Usage: Egm.Replay snapshot-resume-pipe <quotes> --scenario <scenario> --policy <policy> --checkpoint <receipt.json> --restart-epoch <id> --max-quote-age-ms <positive integer>";

const string quoteChartUsage = "Usage: Egm.Replay recorded-quote-receipt|recorded-quote-clock <quotes.jsonl> --max-quote-age-ms <positive integer>";

const string portfolioUsage = "Usage: Egm.Replay portfolio-exposure-preflight <roster.json> <roster-sha256> <account-truth.json> <truth-sha256> <detail.json> <detail-sha256> <marks.json> <marks-sha256>";

if (args.FirstOrDefault() == "portfolio-exposure-preflight" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var roster, var rosterPin, var truth, var truthPin, var detail, var detailPin, var marks, var marksPin])
    {
        Console.Error.WriteLine(portfolioUsage);
        return 2;
    }
    try
    {
        AccountReservationRehearsal.WritePortfolioExposure(roster, rosterPin, truth, truthPin, detail, detailPin, marks, marksPin,
            Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Portfolio exposure preflight failed: {error.Message}");
        return 1;
    }
}

const string portfolioScenarioUsage = "Usage: Egm.Replay portfolio-scenario-cap-review <roster.json> <roster-sha256> <truth.json> <truth-sha256> <detail.json> <detail-sha256> <marks.json> <marks-sha256> <scenario.json> <scenario-sha256> <tapes.json> <tapes-sha256>";

if (args.FirstOrDefault() == "portfolio-scenario-cap-review" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var roster, var rosterPin, var truth, var truthPin, var detail, var detailPin, var marks, var marksPin,
        var scenario, var scenarioPin, var tapes, var tapesPin])
    {
        Console.Error.WriteLine(portfolioScenarioUsage);
        return 2;
    }
    try
    {
        AccountReservationRehearsal.WritePortfolioScenario(roster, rosterPin, truth, truthPin, detail, detailPin, marks, marksPin,
            scenario, scenarioPin, tapes, tapesPin, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException or FormatException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Portfolio scenario cap review failed: {error.Message}");
        return 1;
    }
}

const string accountAllocationUsage = "Usage: Egm.Replay account-reservation-rehearsal <synthetic-account.json>";

if (args.FirstOrDefault() == "account-reservation-rehearsal" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var allocationPath])
    {
        Console.Error.WriteLine(accountAllocationUsage);
        return 2;
    }
    try
    {
        AccountReservationRehearsal.Write(allocationPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Account reservation rehearsal failed: {error.Message}");
        return 1;
    }
}

const string accountEquityUsage = "Usage: Egm.Replay account-equity-rehearsal <synthetic-equity.json>";

if (args.FirstOrDefault() == "account-equity-rehearsal" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var equityPath])
    {
        Console.Error.WriteLine(accountEquityUsage);
        return 2;
    }
    try
    {
        AccountEquityRehearsal.Write(equityPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Account equity rehearsal failed: {error.Message}");
        return 1;
    }
}

const string probabilityReceiptUsage = "Usage: Egm.Replay probability-receipt-rehearsal <synthetic-probability.json>";

if (args.FirstOrDefault() == "probability-receipt-rehearsal" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var probabilityPath])
    {
        Console.Error.WriteLine(probabilityReceiptUsage);
        return 2;
    }
    try
    {
        ProbabilityReceiptRehearsal.Write(probabilityPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Probability receipt rehearsal failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-same-run-paper" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var sameQuotes, var sameScenario, var samePolicy, var sameFixture, var sameSample])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-same-run-paper <quotes> <scenario> <policy> <sealed-receipts> <sample>");
        return 2;
    }
    try
    {
        SyntheticSameRunPaper.Write(sameQuotes, sameScenario, samePolicy, sameFixture, sameSample,
            Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic same-run paper evidence failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-joint-same-run-paper" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var jointQuotes, var jointScenario, var jointPolicy, var jointFixture])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-joint-same-run-paper <quotes> <scenario> <policy> <sealed-receipts>");
        return 2;
    }
    try
    {
        SyntheticSameRunPaper.Write(jointQuotes, jointScenario, jointPolicy, jointFixture, "recorded",
            Console.OpenStandardOutput(), joint: true);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine("Joint synthetic paper evidence could not be verified.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-advisory-observation" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var observationFixture, var observationSample, "--cut", var observationCut] ||
        !long.TryParse(observationCut, NumberStyles.None, CultureInfo.InvariantCulture, out long observationTick))
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-advisory-observation <sealed-fixture> <sample> --cut <observer-tick>");
        return 2;
    }
    try
    {
        SyntheticAdvisoryObservation.Write(observationFixture, observationSample, observationTick, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic advisory observation failed: {error.Message}");
        return 1;
    }
}

const string submissionHistoryUsage = "Usage: Egm.Replay synthetic-submission-history <submission-fixture.json>";

if (args.FirstOrDefault() == "synthetic-submission-history" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var submissionPath])
    {
        Console.Error.WriteLine(submissionHistoryUsage);
        return 2;
    }
    try
    {
        SyntheticSubmissionHistory.Write(submissionPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic submission history failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-marked-opening" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var markedContinuity, var markedCase, var markedLineage, var markedFixture, var markedSample])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-marked-opening <continuity-fixture> <case-id> <lineage-sidecar> <sealed-mark> <sample>");
        return 2;
    }
    try
    {
        AccountReservationRehearsal.WriteMarkedOpening(markedContinuity, markedCase, markedLineage, markedFixture,
            markedSample, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic marked opening exposure failed: {error.Message}");
        return 1;
    }
}

const string reservationPreflightUsage = "Usage: Egm.Replay synthetic-reservation-preflight <continuity-fixture> <case-id> <sidecar>";

if (args.FirstOrDefault() == "synthetic-reservation-preflight" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var continuityPath, var exactCase, var sidecarPath])
    {
        Console.Error.WriteLine(reservationPreflightUsage);
        return 2;
    }
    try
    {
        AccountReservationRehearsal.WritePreflight(continuityPath, exactCase, sidecarPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic reservation preflight failed: {error.Message}");
        return 1;
    }
}

const string accountContinuityUsage = "Usage: Egm.Replay synthetic-account-continuity <account-fixture.json>";

if (args.FirstOrDefault() == "synthetic-account-continuity" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var accountContinuityPath])
    {
        Console.Error.WriteLine(accountContinuityUsage);
        return 2;
    }
    try
    {
        AccountContinuityRehearsal.Write(accountContinuityPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic account continuity failed: {error.Message}");
        return 1;
    }
}

const string syntheticAdaptiveUsage = "Usage: Egm.Replay synthetic-adaptive-envelope <pinned-policy.json> <pinned-paper.json> <authored-requests.json>";

if (args.FirstOrDefault() == "synthetic-adaptive-envelope" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var adaptivePolicy, var adaptivePaper, var adaptiveRequests])
    {
        Console.Error.WriteLine(syntheticAdaptiveUsage);
        return 2;
    }
    try
    {
        SyntheticAdaptiveEnvelope.Write(adaptivePolicy, adaptivePaper, adaptiveRequests, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic adaptive envelope failed: {ex.Message}");
        return 1;
    }
}

const string syntheticMatchedQuantityUsage = "Usage: Egm.Replay synthetic-matched-quantity <pinned-intents-and-quotes.json> <authored-paired-receipts.json>";

if (args.FirstOrDefault() == "synthetic-matched-quantity" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var matchedQuantityManifest, var matchedQuantityReceipts])
    {
        Console.Error.WriteLine(syntheticMatchedQuantityUsage);
        return 2;
    }
    try
    {
        SyntheticMatchedQuantity.Write(matchedQuantityManifest, matchedQuantityReceipts, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic matched quantity failed: {ex.Message}");
        return 1;
    }
}

const string syntheticResearchLookUsage = "Usage: Egm.Replay synthetic-research-look-audit <pinned-batches.json> <authored-receipts.json>";

if (args.FirstOrDefault() == "synthetic-research-look-audit" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var researchBatches, var researchTape])
    {
        Console.Error.WriteLine(syntheticResearchLookUsage);
        return 2;
    }
    try
    {
        SyntheticResearchLookAudit.Write(researchBatches, researchTape, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic research-look audit failed: {ex.Message}");
        return 1;
    }
}

const string syntheticContextPaperUsage = "Usage: Egm.Replay synthetic-context-paper-rehearsal <pinned-fixture.json>";

if (args.FirstOrDefault() == "synthetic-context-paper-rehearsal" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var contextPaperPath])
    {
        Console.Error.WriteLine(syntheticContextPaperUsage);
        return 2;
    }
    try
    {
        SyntheticContextPaperRehearsal.Write(contextPaperPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic context-to-paper rehearsal failed: {ex.Message}");
        return 1;
    }
}

const string syntheticSplitUsage = "Usage: Egm.Replay synthetic-split-audit <frozen-calendar.json> <calendar-id> <authored-rows.json>";

if (args.FirstOrDefault() == "synthetic-split-audit" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var syntheticCalendar, var syntheticCalendarId, var syntheticRows])
    {
        Console.Error.WriteLine(syntheticSplitUsage);
        return 2;
    }
    try
    {
        SyntheticSplitAudit.Write(syntheticCalendar, syntheticCalendarId, syntheticRows, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic split audit failed: {ex.Message}");
        return 1;
    }
}

const string syntheticCommandUsage = "Usage: Egm.Replay synthetic-command-evidence-review <frozen-trust-fixture.json> <authored-requests.json>";

if (args.FirstOrDefault() == "synthetic-command-evidence-review" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var syntheticTrust, var syntheticRequests])
    {
        Console.Error.WriteLine(syntheticCommandUsage);
        return 2;
    }
    try
    {
        SyntheticCommandEvidenceReview.Write(syntheticTrust, syntheticRequests, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        // Even a malformed object may contain caller-chosen field names. Keep diagnostics local and generic.
        Console.Error.WriteLine("Synthetic command evidence review failed: invalid fixture or unavailable output.");
        return 1;
    }
}

const string tradingStatusUsage = "Usage: Egm.Replay synthetic-trading-status-review <fixture.json>";

if (args.FirstOrDefault() == "synthetic-trading-status-review" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var statusFixture])
    {
        Console.Error.WriteLine(tradingStatusUsage);
        return 2;
    }
    try
    {
        SyntheticTradingStatusReview.Write(statusFixture, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic trading-status review failed: {ex.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-bar-availability" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var barTape, var barTapeSha256, var cutTick, var throughOrdinal])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-bar-availability <tape.json> <tape-sha256> <cut-tick> <through-physical-ordinal-at-tick>");
        return 2;
    }
    try
    {
        SyntheticBarAvailability.Write(barTape, barTapeSha256, cutTick, throughOrdinal, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticBarRefusal or CostStudyRefusal
            ? $"Synthetic bar availability failed: {error.Message}"
            : "Synthetic bar availability failed: invalid bar tape or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-benchmark-context" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var benchmarkPlan, var benchmarkPlanPin, var contextTarget, var contextTargetPin,
        var contextBenchmark, var contextBenchmarkPin])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-benchmark-context <plan.json> <plan-sha256> <target.jsonl> <target-sha256> <benchmark.jsonl> <benchmark-sha256>");
        return 2;
    }
    try
    {
        SyntheticBenchmarkContext.Write(benchmarkPlan, benchmarkPlanPin, contextTarget, contextTargetPin,
            contextBenchmark, contextBenchmarkPin, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticBenchmarkRefusal or CostStudyRefusal
            ? $"Synthetic benchmark context failed: {error.Message}"
            : "Synthetic benchmark context failed: invalid fixture or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-advisory-budget" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var budgetPlan, var budgetPlanPin, var advisoryFixture, var advisoryFixturePin])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-advisory-budget <plan.json> <plan-sha256> <fixture.json> <fixture-sha256>");
        return 2;
    }
    try
    {
        SyntheticAdvisoryBudget.Write(budgetPlan, budgetPlanPin, advisoryFixture, advisoryFixturePin,
            Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticAdvisoryBudgetRefusal or CostStudyRefusal
            ? $"Synthetic advisory budget failed: {error.Message}"
            : "Synthetic advisory budget failed: invalid fixture or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-paper-cost-basis" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var costBasisPlan, var costBasisPlanPin, var costBasisQuotes, var costBasisQuotePin,
        var costBasisScenario, var costBasisScenarioPin, var costBasisLedger, var costBasisLedgerPin])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-paper-cost-basis <plan.json> <plan-sha256> <quotes.jsonl> <quote-sha256> <scenario.json> <scenario-sha256> <ledger.jsonl> <ledger-sha256>");
        return 2;
    }
    try
    {
        SyntheticPaperCostBasis.Write(costBasisPlan, costBasisPlanPin, costBasisQuotes, costBasisQuotePin,
            costBasisScenario, costBasisScenarioPin, costBasisLedger, costBasisLedgerPin, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException or KeyNotFoundException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticPaperCostBasisRefusal or CostStudyRefusal
            ? $"Synthetic paper cost basis failed: {error.Message}"
            : "Synthetic paper cost basis failed: invalid fixture, ledger mismatch, or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-paper-campaign" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var campaignPlan, var campaignPlanPin, var campaignFlows, var campaignFlowPin,
        var campaignChecks, var campaignCheckPin, var childPins, var childPinsPin, var campaignRoot])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-paper-campaign <plan> <plan-sha256> <flows> <flows-sha256> <checkpoints> <checkpoints-sha256> <child-pins> <child-pins-sha256> <trusted-child-root>");
        return 2;
    }
    try
    {
        SyntheticPaperCampaign.Write(campaignPlan, campaignPlanPin, campaignFlows, campaignFlowPin,
            campaignChecks, campaignCheckPin, childPins, childPinsPin, campaignRoot, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException or KeyNotFoundException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticPaperCampaignRefusal or SyntheticPaperCostBasisRefusal or CostStudyRefusal
            ? $"Synthetic paper campaign failed: {error.Message}"
            : "Synthetic paper campaign failed: invalid fixture, ledger mismatch, or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-fenced-paper" && args is not [_, "--max-quote-age-ms", _])
{
    int count = args.ElementAtOrDefault(1) switch
    {
        "seed" => 8,
        "inspect" or "step" => 13,
        "claim" => 14,
        _ => -1
    };
    if (args.Length != count)
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-fenced-paper seed|inspect|claim|step <private-store> <quotes> <scenario> <policy> <checkpoint> <checkpoint-sha256> [<generation> <run> <epoch> <revision> <snapshot-sha256>] [<successor-epoch>]");
        return 2;
    }
    try
    {
        SyntheticFencedPaper.Execute(args[1], args[2..], Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException or KeyNotFoundException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is SyntheticFencedPaperRefusal or CostStudyRefusal
            ? $"Synthetic paper fence refused: {error.Message}"
            : "Synthetic paper fence refused: invalid or unavailable local fixture evidence.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-paper-controls" && args is not [_, "--max-quote-age-ms", _])
{
    if (args.Length != 9 || !SyntheticCommandEvidenceReview.HasNativeRequestPin(args[^1]))
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-paper-controls <quotes> <primary-scenario> <primary-policy> <continuation-scenario> <continuation-policy> <authored-trust> <requests> <requests-sha256>");
        return 2;
    }
    try
    {
        SyntheticCommandEvidenceReview.WriteNative(args[1..], Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or InvalidOperationException or OverflowException
        or KeyNotFoundException or NullReferenceException or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Synthetic paper controls refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-paper-match" && args is not [_, "--max-quote-age-ms", _])
{
    if (args.Length != 9 || !PinnedSyntheticInput.IsPin(args[2]) || !PinnedSyntheticInput.IsPin(args[4]) ||
        !PinnedSyntheticInput.IsPin(args[6]) || !PinnedSyntheticInput.IsPin(args[8]))
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-paper-match <quotes> <quotes-sha256> <allowances> <allowances-sha256> <opening> <opening-sha256> <plan> <plan-sha256>");
        return 2;
    }
    try
    {
        SyntheticPaperMatch.Write(args[1..], Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or InvalidOperationException or OverflowException
        or KeyNotFoundException or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Synthetic paper match refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-shared-budget" && args is not [_, "--max-quote-age-ms", _])
{
    if (args.Length != 9 || !PinnedSyntheticInput.IsPin(args[2]) || !PinnedSyntheticInput.IsPin(args[4]) ||
        !PinnedSyntheticInput.IsPin(args[6]) || !PinnedSyntheticInput.IsPin(args[8]))
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-shared-budget <quotes> <quotes-sha256> <opening> <opening-sha256> <tape> <tape-sha256> <plan> <plan-sha256>");
        return 2;
    }
    try
    {
        SyntheticSharedBudget.Write(args[1..], Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or InvalidOperationException or OverflowException
        or KeyNotFoundException or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Synthetic shared budget refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}

const string eventWindowUsage = "Usage: Egm.Replay synthetic-event-window-review <event-window-fixture.json>";

if (args.FirstOrDefault() == "synthetic-event-window-review" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var eventFixture])
    {
        Console.Error.WriteLine(eventWindowUsage);
        return 2;
    }
    try
    {
        SyntheticEventWindowReview.Write(eventFixture, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic event-window review failed: {ex.Message}");
        return 1;
    }
}

const string fixtureLookupUsage = "Usage: Egm.Replay synthetic-probability-fixture-lookup <sealed-catalog.json> <queries.json>";

if (args.FirstOrDefault() == "synthetic-probability-fixture-lookup" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var catalogPath, var queryPath])
    {
        Console.Error.WriteLine(fixtureLookupUsage);
        return 2;
    }
    try
    {
        FrozenProbabilityFixtureLookup.Write(catalogPath, queryPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic probability fixture lookup failed: {ex.Message}");
        return 1;
    }
}

const string technicalReplayUsage = "Usage: Egm.Replay synthetic-replay-technical-evidence <pinned-synthetic-quotes.jsonl> [--measure-local]";

if (args.FirstOrDefault() == "synthetic-replay-technical-evidence" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, _] and not [_, _, "--measure-local"])
    {
        Console.Error.WriteLine(technicalReplayUsage);
        return 2;
    }
    try
    {
        SyntheticReplayTechnicalEvidence.Write(args[1], args.Length == 3, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic replay technical evidence failed: {ex.Message}");
        return 1;
    }
}

const string linkedExitHistoryUsage = "Usage: Egm.Replay synthetic-linked-exit-history <linked-exit-fixture.json>";

if (args.FirstOrDefault() == "synthetic-linked-exit-history" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var linkedExitPath])
    {
        Console.Error.WriteLine(linkedExitHistoryUsage);
        return 2;
    }
    try
    {
        SyntheticLinkedExitHistory.Write(linkedExitPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic linked exit history failed: {ex.Message}");
        return 1;
    }
}

const string replacementHistoryUsage = "Usage: Egm.Replay synthetic-replacement-history <replacement-fixture.json>";

if (args.FirstOrDefault() == "synthetic-replacement-history" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, _])
    {
        Console.Error.WriteLine(replacementHistoryUsage);
        return 2;
    }
    try
    {
        SyntheticReplacementHistory.Write(args[1], Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidDataException
        or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic replacement history failed: {ex.Message}");
        return 1;
    }
}

const string protectiveExitUsage = "Usage: Egm.Replay synthetic-protective-exit <protection-fixture.json>";

if (args.FirstOrDefault() == "synthetic-protective-exit" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var protectionPath])
    {
        Console.Error.WriteLine(protectiveExitUsage);
        return 2;
    }
    try
    {
        ProtectiveExitHistory.Write(protectionPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic protective exit failed: {error.Message}");
        return 1;
    }
}

const string executionAmendmentUsage = "Usage: Egm.Replay synthetic-execution-amendments <quotes> <scenario> <ledger> <amendments>";

if (args.FirstOrDefault() == "synthetic-execution-amendments" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var sourceQuotes, var sourceScenario, var sourceLedger, var tapePath])
    {
        Console.Error.WriteLine(executionAmendmentUsage);
        return 2;
    }
    try
    {
        SyntheticExecutionAdjustments.Write(sourceQuotes, sourceScenario, sourceLedger, tapePath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic execution amendments failed: {error.Message}");
        return 1;
    }
}

const string syntheticBrierUsage = "Usage: Egm.Replay synthetic-brier-score <forecast-fixture.json> <barrier-report.json>";

if (args.FirstOrDefault() == "synthetic-brier-score" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var forecastPath, var labelPath])
    {
        Console.Error.WriteLine(syntheticBrierUsage);
        return 2;
    }
    try
    {
        SyntheticBrierScore.Write(forecastPath, labelPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic Brier score failed: {error.Message}");
        return 1;
    }
}

const string barrierLabelUsage = "Usage: Egm.Replay synthetic-barrier-labels <synthetic-study.json> <barrier-plan.json>";

if (args.FirstOrDefault() == "synthetic-barrier-labels" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var studyPath, var barrierPlan])
    {
        Console.Error.WriteLine(barrierLabelUsage);
        return 2;
    }
    try
    {
        StrategyStudy.Write(studyPath, Console.OpenStandardOutput(), StrategyProjection.BarrierLabels, barrierPlan);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic barrier labels failed: {error.Message}");
        return 1;
    }
}

if (args.Length != 3 && (args.FirstOrDefault() is "recorded-quote-receipt" or "recorded-quote-clock"))
{
    if (args is not [_, var chartQuotes, "--max-quote-age-ms", var chartAge] ||
        !int.TryParse(chartAge, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(quoteChartUsage);
        return 2;
    }
    try
    {
        RecordedQuoteEvidence.Write(chartQuotes, limit, Console.OpenStandardOutput(), args[0] == "recorded-quote-clock");
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException or
        InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Recorded quote chart receipt failed: {error.Message}");
        return 1;
    }
}

if (args is ["--help"])
{
    Console.WriteLine(usage);
    return 0;
}

if (args.FirstOrDefault() is "synthetic-retained-artifact-capture" or "synthetic-retained-artifact-inspect" &&
    args is not [_, "--max-quote-age-ms", _])
{
    try
    {
        if (args is ["synthetic-retained-artifact-capture", var artifactQuotes, var artifactScenario, var artifactPolicy,
            ("5" or "6") and var captureHead])
        {
            SyntheticRetainedHandoff.CaptureArtifact(artifactQuotes, artifactScenario, artifactPolicy,
                captureHead == "5" ? 5 : 6, Console.OpenStandardOutput());
            return 0;
        }
        if (args is ["synthetic-retained-artifact-inspect", var retainedFile, ("5" or "6") and var inspectHead, var historyPin])
        {
            SyntheticRetainedHandoff.InspectArtifact(retainedFile, inspectHead == "5" ? 5 : 6,
                historyPin, Console.OpenStandardOutput());
            return 0;
        }
        Console.Error.WriteLine("Usage: synthetic-retained-artifact-capture <quotes> <scenario> <policy> 5|6; or synthetic-retained-artifact-inspect <artifact> 5|6 <history-sha256>");
        return 2;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic retained artifact failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-retained-handoff" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var handoffQuotes, var handoffScenario, var handoffPolicy])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-retained-handoff <quotes> <scenario> <policy>");
        return 2;
    }
    try
    {
        SyntheticRetainedHandoff.Write(handoffQuotes, handoffScenario, handoffPolicy, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic retained handoff failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "synthetic-paired-block-omission" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var study, var roster, var blockCase])
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-paired-block-omission <study.json> <sealed-roster.json> <case>");
        return 2;
    }
    try
    {
        StrategyStudy.Write(study, Console.OpenStandardOutput(), StrategyProjection.BlockOmission, roster, blockCase);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic paired block omission failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "strategy-entry-latency" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var latencyStudy, var studySha256, var latencyPlan, var latencyPlanSha256])
    {
        Console.Error.WriteLine("Usage: Egm.Replay strategy-entry-latency <study.json> <study-sha256> <plan.json> <plan-sha256>");
        return 2;
    }
    try
    {
        StrategyStudy.WriteEntryLatency(latencyStudy, studySha256, latencyPlan, latencyPlanSha256, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine(error is LatencyStudyRefusal or CostStudyRefusal
            ? $"Synthetic entry-latency sensitivity failed: {error.Message}"
            : "Synthetic entry-latency sensitivity failed: invalid study input or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "strategy-cost-sensitivity" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, var costStudy, var studySha256, var costPlan, var costPlanSha256])
    {
        Console.Error.WriteLine("Usage: Egm.Replay strategy-cost-sensitivity <study.json> <study-sha256> <plan.json> <plan-sha256>");
        return 2;
    }
    try
    {
        StrategyStudy.WriteCostSensitivity(costStudy, studySha256, costPlan, costPlanSha256, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        // Do not echo file paths or arbitrary fields from malformed input.
        Console.Error.WriteLine(error is CostStudyRefusal
            ? $"Synthetic cost sensitivity failed: {error.Message}"
            : "Synthetic cost sensitivity failed: invalid study input or local I/O failure.");
        return 1;
    }
}

if (args.FirstOrDefault() == "strategy-sealed-phase" && args is not [_, "--max-quote-age-ms", _])
{
    if (args is not [_, "development" or "holdout", var phaseInput, var phasePin, var phaseCalendar, var phaseCalendarPin] ||
        !PinnedSyntheticInput.IsPin(phasePin) || !PinnedSyntheticInput.IsPin(phaseCalendarPin))
    {
        Console.Error.WriteLine("Usage: Egm.Replay strategy-sealed-phase development|holdout <study> <study-sha256> <calendar> <calendar-sha256>");
        return 2;
    }
    try
    {
        StrategyStudy.WriteSealedPhase(args[1], phaseInput, phasePin, phaseCalendar, phaseCalendarPin, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException or InvalidDataException
        or ArgumentException or InvalidOperationException or OverflowException or KeyNotFoundException
        or EntryPointNotFoundException or DllNotFoundException)
    {
        Console.Error.WriteLine("Synthetic sealed strategy phase refused: invalid or unavailable fixture evidence.");
        return 1;
    }
}

if (args is ["strategy-study", _] || args.FirstOrDefault() is "strategy-exit-audit" or "strategy-matched-report" or "strategy-selector-report")
{
    var (projection, title, help) = args[0] switch
    {
        "strategy-selector-report" => (StrategyProjection.Selector, "Strategy selector report", selectorUsage),
        "strategy-matched-report" => (StrategyProjection.Matched, "Strategy matched report", matchedUsage),
        "strategy-exit-audit" => (StrategyProjection.ExitAudit, "Strategy exit audit", exitAuditUsage),
        _ => (StrategyProjection.Study, "Strategy study", studyUsage)
    };
    if (args.Length != 2)
    {
        Console.Error.WriteLine(help);
        return 2;
    }
    try
    {
        StrategyStudy.Write(args[1], Console.OpenStandardOutput(), projection);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"{title} failed: {error.Message}");
        return 1;
    }
}

if (args is ["capture-readiness", var capturePath, "--max-quote-age-ms", var ca])
{
    if (!int.TryParse(ca, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(captureUsage);
        return 2;
    }
    try
    {
        CaptureReadiness.Write(capturePath, limit, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Capture readiness failed: {error.Message}");
        return 1;
    }
}

if (args is ["reconnect-rehearsal", var pre, var post, "--boundary-at-utc", var boundary, "--max-quote-age-ms", var ra])
{
    if (!int.TryParse(ra, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0 ||
        !ReconnectRehearsal.TryBoundary(boundary, out var at))
    {
        Console.Error.WriteLine(reconnectUsage);
        return 2;
    }
    try
    {
        ReconnectRehearsal.Write(pre, post, at, limit, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Reconnect rehearsal failed: {error.Message}");
        return 1;
    }
}

if (args is ["cash-report", var ledgerPath])
{
    try
    {
        PaperCashReport.Write(ledgerPath, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is IOException or UnauthorizedAccessException or InvalidDataException or ArgumentException)
    {
        Console.Error.WriteLine($"Cash report failed: {error.Message}");
        return 1;
    }
}

if (args.FirstOrDefault() == "paper-recap")
{
    if (args is not ["paper-recap", _, "--scenario", _, "--ledger", _, "--max-quote-age-ms", _] ||
        !int.TryParse(args[7], NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(recapUsage);
        return 2;
    }
    var recapReader = new QuoteReplayReader(limit);
    try
    {
        PaperSessionRecap.Write(args[1], args[3], args[5], limit, recapReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = recapReader.LineNumber > 0 ? $" at quote line {recapReader.LineNumber}" : "";
        Console.Error.WriteLine($"Paper recap failed{location}: {error.Message}");
        return 1;
    }
}

if (args is ["verify-ledger", var verifyQuotes, "--scenario", var verifyScenario,
             "--ledger", var verifyLedger, "--max-quote-age-ms", var verifyAge])
{
    if (!int.TryParse(verifyAge, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(verifyUsage);
        return 2;
    }
    var verificationReader = new QuoteReplayReader(limit);
    try
    {
        PaperLedgerVerification.Write(verifyQuotes, verifyScenario, verifyLedger, limit,
            verificationReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = verificationReader.LineNumber > 0 ? $" at quote line {verificationReader.LineNumber}" : "";
        Console.Error.WriteLine($"Verification failed{location}: {error.Message}");
        return 1;
    }
}

if (args.Length != 3 && args.FirstOrDefault() == "paper-unit-cap-receipt")
{
    if (args is not [_, var quotesPath, "--scenario", var receiptScenario, "--policy", var receiptPolicy,
        "--max-quote-age-ms", var receiptAge] ||
        !int.TryParse(receiptAge, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(unitCapUsage);
        return 2;
    }
    var unitCapReader = new QuoteReplayReader(limit);
    try
    {
        PaperUnitCapEvidence.Write(quotesPath, receiptScenario, receiptPolicy, limit, unitCapReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Paper unit-cap receipt failed: {error.Message}");
        return 1;
    }
}

if (args is ["risk-rehearsal" or "risk-exposure-audit", var riskQuotes, "--scenario", var riskScenario,
             "--policy", var policyPath, "--max-quote-age-ms", var riskAge])
{
    bool exposureAudit = args[0] == "risk-exposure-audit";
    if (!int.TryParse(riskAge, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(exposureAudit ? exposureAuditUsage : riskUsage);
        return 2;
    }
    var riskReader = new QuoteReplayReader(limit);
    try
    {
        if (exposureAudit)
            RiskExposureAudit.Write(riskQuotes, riskScenario, policyPath, limit, riskReader, Console.OpenStandardOutput());
        else
            RiskRehearsal.Run(riskQuotes, riskScenario, policyPath, limit, riskReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = riskReader.LineNumber > 0 ? $" at quote line {riskReader.LineNumber}" : "";
        var operation = exposureAudit ? "Risk exposure audit" : "Risk rehearsal";
        Console.Error.WriteLine($"{operation} failed{location}: {error.Message}");
        return 1;
    }
}

if (args is ["snapshot-rehearsal", var sq, "--scenario", var ss, "--policy", var sp, "--max-quote-age-ms", var sa])
{
    if (!int.TryParse(sa, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(snapshotUsage);
        return 2;
    }
    try
    {
        SnapshotRehearsal.Write(sq, ss, sp, limit, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Snapshot rehearsal failed: {error.Message}");
        return 1;
    }
}

if (args is ["engine-rehearsal", var eq, "--scenario", var es, "--policy", var ep, "--max-quote-age-ms", var ea])
{
    if (!int.TryParse(ea, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(engineUsage);
        return 2;
    }
    try
    {
        if (IncrementalRehearsal.Write(eq, es, ep, limit, Console.OpenStandardOutput())) return 0;
        Console.Error.WriteLine("Engine rehearsal faulted; stdout contains prior validated checkpoints only.");
        return 1;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Engine rehearsal failed: {error.Message}");
        return 1;
    }
}

if (args is ["snapshot-pipe", var pq, "--scenario", var ps, "--policy", var pp, "--max-quote-age-ms", var pa])
{
    if (!int.TryParse(pa, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(pipeUsage);
        return 2;
    }
    try
    {
        return SnapshotPipe.Write(pq, ps, pp, limit, Console.OpenStandardOutput()) ? 0 : 1;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Snapshot pipe failed: {error.Message}");
        return 1;
    }
}

if (args is ["drain-rehearsal", var dq, "--scenario", var ds, "--policy", var dp, "--after-actions", var cut,
             "--max-quote-age-ms", var da])
{
    if (!int.TryParse(cut, NumberStyles.None, CultureInfo.InvariantCulture, out int count) ||
        !int.TryParse(da, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(drainUsage);
        return 2;
    }
    var drainReader = new QuoteReplayReader(limit);
    try
    {
        RiskRehearsal.Run(dq, ds, dp, limit, drainReader, Console.OpenStandardOutput(), count);
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = drainReader.LineNumber > 0 ? $" at quote line {drainReader.LineNumber}" : "";
        Console.Error.WriteLine($"Drain rehearsal failed{location}: {error.Message}");
        return 1;
    }
}

if (args.Length != 3 && args.FirstOrDefault() == "synthetic-checkpoint-timing")
{
    if (args is not [_, var timingQuotes, "--scenario", var timingScenario, "--policy", var timingPolicy,
            "--checkpoint", var timingReceipt, "--restart-epoch", var timingEpoch, "--max-quote-age-ms", var timingAge] ||
        !int.TryParse(timingAge, NumberStyles.None, CultureInfo.InvariantCulture, out var timingLimit) ||
        timingLimit <= 0 || !SnapshotCodec.IsId(timingEpoch))
    {
        Console.Error.WriteLine("Usage: Egm.Replay synthetic-checkpoint-timing <quotes> --scenario <scenario> --policy <policy> --checkpoint <receipt> --restart-epoch <id> --max-quote-age-ms <positive integer>");
        return 2;
    }
    try
    {
        EngineCheckpointTiming.Write(timingQuotes, timingScenario, timingPolicy, timingLimit, timingReceipt,
            timingEpoch, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        Console.Error.WriteLine($"Synthetic checkpoint timing failed: {error.Message}");
        return 1;
    }
}

string? scenarioPath = null;
// Preserve the three-argument legacy quote filename route even for command-like names.
if (args.Length != 3 && args.FirstOrDefault() is "engine-checkpoint" or "engine-inspect-checkpoint" or "engine-resume" or "snapshot-resume-pipe")
{
    var (mode, modeUsage) = args[0] switch
    {
        "snapshot-resume-pipe" => (EngineCheckpointOutput.ResumePipe, resumePipeUsage),
        "engine-resume" => (EngineCheckpointOutput.ResumeReport, engineResumeUsage),
        "engine-inspect-checkpoint" => (EngineCheckpointOutput.Inspection, engineInspectUsage),
        _ => (EngineCheckpointOutput.Receipt, engineCheckpointUsage)
    };
    bool resume = mode is EngineCheckpointOutput.ResumeReport or EngineCheckpointOutput.ResumePipe;
    bool fromReceipt = mode != EngineCheckpointOutput.Receipt;
    bool shape = mode switch
    {
        EngineCheckpointOutput.ResumeReport or EngineCheckpointOutput.ResumePipe =>
            args is [_, _, "--scenario", _, "--policy", _, "--checkpoint", _, "--restart-epoch", _, "--max-quote-age-ms", _],
        EngineCheckpointOutput.Inspection => args is [_, _, "--scenario", _, "--policy", _, "--checkpoint", _, "--max-quote-age-ms", _],
        _ => args is [_, _, "--scenario", _, "--policy", _, "--after-actions", _, "--max-quote-age-ms", _]
    };
    int requestedCut = 0;
    if (!shape || !int.TryParse(args[^1], NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0 ||
        (resume ? !SnapshotCodec.IsId(args[9]) :
         !fromReceipt && !int.TryParse(args[7], NumberStyles.None, CultureInfo.InvariantCulture, out requestedCut)))
    {
        Console.Error.WriteLine(modeUsage);
        return 2;
    }
    try
    {
        if (EngineCheckpoint.Write(args[1], args[3], args[5], limit, fromReceipt ? null : requestedCut,
            fromReceipt ? args[7] : null, resume ? args[9] : null, mode, Console.OpenStandardOutput())) return 0;
        if (mode != EngineCheckpointOutput.ResumePipe)
            Console.Error.WriteLine("Engine resume faulted after checkpoint; stdout contains prior validated state only.");
        return 1;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        string operation = mode == EngineCheckpointOutput.ResumePipe ? "Snapshot resume pipe" : "Engine checkpoint";
        Console.Error.WriteLine($"{operation} failed: {error.Message}");
        return 1;
    }
}

if (args.Length != 3 && args.FirstOrDefault() is "risk-checkpoint" or "risk-resume")
{
    bool resuming = args[0] == "risk-resume";
    bool shape = resuming
        ? args is [_, _, "--scenario", _, "--policy", _, "--prefix", _, "--checkpoint", _, "--max-quote-age-ms", _]
        : args is [_, _, "--scenario", _, "--policy", _, "--prefix", _, "--max-quote-age-ms", _];
    if (!shape || !int.TryParse(args[^1], NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(resuming ? resumeUsage : checkpointUsage);
        return 2;
    }
    var restartReader = new QuoteReplayReader(limit);
    try
    {
        RiskRestart.Write(args[1], args[3], args[5], args[7], resuming ? args[9] : null,
            limit, restartReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = restartReader.LineNumber > 0 ? $" (read through quote line {restartReader.LineNumber})" : "";
        Console.Error.WriteLine($"Risk replay cursor failed{location}: {error.Message}");
        return 1;
    }
}
string path;
string age;
switch (args)
{
    case [var quoteFile, "--max-quote-age-ms", var legacyAge]:
        path = quoteFile;
        age = legacyAge;
        break;
    case ["paper", var quotes, "--scenario", var scenario, "--max-quote-age-ms", var paperAge]:
        path = quotes;
        scenarioPath = scenario;
        age = paperAge;
        break;
    default:
        Console.Error.WriteLine(args.FirstOrDefault() switch { "paper" => paperUsage, "verify-ledger" => verifyUsage, "risk-rehearsal" => riskUsage, "risk-exposure-audit" => exposureAuditUsage, "drain-rehearsal" => drainUsage, "strategy-study" => studyUsage, "capture-readiness" => captureUsage, "reconnect-rehearsal" => reconnectUsage, "snapshot-rehearsal" => snapshotUsage, "engine-rehearsal" => engineUsage, "snapshot-pipe" => pipeUsage, _ => usage });
        return 2;
}

if (!int.TryParse(age, NumberStyles.None, CultureInfo.InvariantCulture, out var maxQuoteAgeMs) || maxQuoteAgeMs <= 0)
{
    Console.Error.WriteLine(scenarioPath is null ? usage : paperUsage);
    return 2;
}

var reader = new QuoteReplayReader(maxQuoteAgeMs);
try
{
    if (scenarioPath is null)
    {
        foreach (var audit in reader.Read(File.ReadLines(path)))
            Console.WriteLine(JsonSerializer.Serialize(audit, QuoteReplayReader.Json));
    }
    else
    {
        var scenario = PaperScenario.Load(path, scenarioPath);
        using var writer = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false));
        new PaperOrderProcessor(new PaperLedger(writer)).Run(scenario, reader, maxQuoteAgeMs);
    }
}
catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
    or InvalidDataException or ArgumentException or OverflowException)
{
    var location = reader.LineNumber > 0 ? $" at line {reader.LineNumber}" : "";
    Console.Error.WriteLine($"Replay failed{location}: {error.Message}");
    return 1;
}

return 0;
