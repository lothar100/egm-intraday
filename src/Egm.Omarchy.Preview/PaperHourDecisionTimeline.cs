namespace Egm.Omarchy.Preview;

internal sealed partial class PaperHourMode
{
    // All labels translate the already checked native cut. This does not
    // evaluate another rule, consult the selected chart, or read forecasts.
    private static string DecisionTimeline(OwnerCut cut)
    {
        string quote=cut.QuoteStatus switch
        {
            "ready" => "Ready",
            "sequenceGap" or "staleQuote" or "marketHalted" => $"Unavailable ({cut.QuoteStatus})",
            _ => throw new InvalidDataException("Unknown native quote state.")
        };
        var action=cut.Attempts.SingleOrDefault();
        string admission="No attempt",cap="Not evaluated",order="No action",fill="No fill",identity="";
        if (action is { } a)
        {
            string name=a.Owner switch
            {
                "momentum" => "Momentum Watch",
                "range" => "Range Guard",
                _ => throw new InvalidDataException("Unknown native decision owner.")
            };
            identity=$"\nEvidence: {name} | action {a.Id} | order {a.OrderId}";
            admission=(a.Type,a.Outcome,a.Reason) switch
            {
                ("submit","rejected","quoteNotReady") => "Not reached (quote not ready)",
                ("submit","rejected","workingOrderExists") => "Blocked (working order)",
                ("submit","rejected","potentialUnitCap") when a.NativeCap is { Passed:false } => "Blocked (unit cap)",
                ("submit","accepted",null) => "Accepted",
                ("requestCancel" or "confirmCancel" or "fill","accepted",null) => "Not a new submission",
                _ => throw new InvalidDataException("Unknown native admission evidence.")
            };
            if (a.NativeCap is { } evaluated)
                cap=evaluated.Passed ? "100% Pass" : "0% Block";
            order=(a.Type,a.Outcome) switch
            {
                (_,"rejected") => "Refused",
                ("submit","accepted") => "Working order opened",
                ("requestCancel","accepted") => "Cancel requested (still working)",
                ("confirmCancel","accepted") => "Cancel confirmed (remaining leaves released)",
                ("fill","accepted") => "Accepted fill recorded",
                _ => throw new InvalidDataException("Unknown native order action.")
            };
            if (a.Fill is { } f)
                fill=FormattableString.Invariant($"Accepted simulated {f.Side} {f.Units} at {f.Price:F2} (synthetic quote units)");
        }
        return $"\n\nRecorded TEST decision\nQuote: {quote} → Admission: {admission} → Unit cap: {cap}\n"
            + $"Order action: {order} → Fill: {fill}" + identity;
    }
}

