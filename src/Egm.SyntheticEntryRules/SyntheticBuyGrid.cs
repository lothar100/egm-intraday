namespace Egm.SyntheticEntryRules;

// One pure terms policy shared by the two opt-in consumers. Scope and authority remain with the callers.
internal readonly record struct SyntheticBuyGrid(int Tick,int Step,int Minimum,int PotentialCap,int Ceiling,int Multiplier)
{
    internal BuyGridMeasure Measure(int quantity,int limit,int ask,int inUse)
    {
        int nominal=checked(quantity*limit*Multiplier),open=checked(PotentialCap-inUse);
        return new(limit%Tick==0,quantity%Step==0,nominal,nominal>=Minimum,open,quantity<=open,
            nominal<=Ceiling,checked(quantity*ask*Multiplier),AskPermitted(ask,limit));
    }
    internal static bool AskPermitted(int ask,int limit)=>ask<=limit;
}
internal readonly record struct BuyGridMeasure(bool ValidLimitTick,bool ValidQuantityStep,int Nominal,bool MinOk,int Open,
    bool NativeCapOk,bool CashCapOk,int AskValued,bool AskBelowOrAtLimit);
