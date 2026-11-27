using Egm.Snapshot;

namespace Egm.Replay;

internal static class SnapshotPipe
{
    internal static bool Write(string quotes, string scenario, string policy, int age, Stream stdout)
    {
        var frozen = RiskRehearsal.LoadPinned(quotes, scenario, policy);
        using var authority = new IncrementalRiskAuthority(frozen.Scenario, frozen.Policy, age);
        return Write(authority, stdout);
    }

    internal static bool Write(IncrementalRiskAuthority authority, Stream stdout)
    {
        bool writable = true;
        Publish();
        EngineStep step;
        while ((step = authority.Advance()) is EngineStep.ActionPublished or EngineStep.Completed)
        {
            Publish();
            if (step == EngineStep.Completed) break;
        }
        if (step == EngineStep.Completed)
        {
            if (!writable) Console.Error.WriteLine("Observer pipe unavailable; bounded paper replay completed.");
            Console.Error.WriteLine($"Snapshot pipe completed at revision {authority.Current.Revision}; risk SHA-256 {authority.FinalRiskReportSha256}.");
            return true;
        }
        Console.Error.WriteLine($"Snapshot pipe paper replay faulted after revision {authority.Current.Revision}: {authority.FaultReason}");
        return false;

        void Publish()
        {
            if (!writable) return;
            try { SnapshotFraming.Write(stdout, authority.Read()!); }
            catch (IOException) { writable = false; }
        }
    }
}
