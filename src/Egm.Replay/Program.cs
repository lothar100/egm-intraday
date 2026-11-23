using System.Globalization;
using System.Text;
using System.Text.Json;
using Egm.Replay;

const string usage = "Usage: Egm.Replay <quotes.jsonl> --max-quote-age-ms <positive integer>";
const string paperUsage = "Usage: Egm.Replay paper <quotes.jsonl> --scenario <scenario.json> --max-quote-age-ms <positive integer>";

const string verifyUsage = "Usage: Egm.Replay verify-ledger <quotes.jsonl> --scenario <scenario.json> --ledger <ledger.jsonl> --max-quote-age-ms <positive integer>";

const string riskUsage = "Usage: Egm.Replay risk-rehearsal <quotes.jsonl> --scenario <scenario.json> --policy <policy.json> --max-quote-age-ms <positive integer>";

if (args is ["--help"])
{
    Console.WriteLine(usage);
    return 0;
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

if (args is ["risk-rehearsal", var riskQuotes, "--scenario", var riskScenario,
             "--policy", var policyPath, "--max-quote-age-ms", var riskAge])
{
    if (!int.TryParse(riskAge, NumberStyles.None, CultureInfo.InvariantCulture, out int limit) || limit <= 0)
    {
        Console.Error.WriteLine(riskUsage);
        return 2;
    }
    var riskReader = new QuoteReplayReader(limit);
    try
    {
        RiskRehearsal.Run(riskQuotes, riskScenario, policyPath, limit, riskReader, Console.OpenStandardOutput());
        return 0;
    }
    catch (Exception error) when (error is JsonException or IOException or UnauthorizedAccessException
        or InvalidDataException or ArgumentException or OverflowException or InvalidOperationException)
    {
        var location = riskReader.LineNumber > 0 ? $" at quote line {riskReader.LineNumber}" : "";
        Console.Error.WriteLine($"Risk rehearsal failed{location}: {error.Message}");
        return 1;
    }
}

string? scenarioPath = null;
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
        Console.Error.WriteLine(args.FirstOrDefault() switch { "paper" => paperUsage, "verify-ledger" => verifyUsage, "risk-rehearsal" => riskUsage, _ => usage });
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
