using Egm.Replay;
using static Egm.Replay.HydrationWire;

internal static partial class HydrationAuthority
{
    // Exact synthetic malformed bytes only. This read-only test cannot
    // accept an arbitrary new digest or start/restore a processor.
    private static readonly Role[] Faults =
    [
        new("cancel-pending-broken.json",1382,"7e6cafdbacebe127257366b3fa9e40f4f58d6a41248f60374fe9108f6a2b5a2a"),
        new("coherent-extra-roster.json",1418,"6a2d2434f397507dc3a154a0f17a9a85b09d57ca317f903e55c92d2a3b33a9d5"),
        new("missing-old-fill.json",1265,"db96d88b49755ec88938ee1d724269282d79480f5d29573a91bdc01b7bb0eda5"),
        new("missing-rejected-id.json",1291,"b2256c77ddb5e1cb9fddb772bcf326f4cc8914429e8effe889eb97fa91cb22c3"),
        new("noncanonical-lexical-int.json",1383,"bfde4f56d3106887efb5a64c47ced84596f3ed83cae7f019e0fd55473f591bad"),
        new("repeated-schema-field.json",1399,"8d79ee2d80b52c768ff56b016912319d53e89c5f33feec9b5dd19ffc640344a5"),
        new("torn-copy.json",1360,"154658a91cfa2d3e067a127d3f6def60e20fe850e776675cca122503ab09a5d8"),
        new("working-leaves-mismatch.json",1381,"4238bea4d9ff67cb0d0caca44b467e6efd779a1034c77475fb66f9e996eeb7da"),
        new("wrong-book-scope.json",1381,"ae146d76223b67090c4ed6c663ef25997ce4d9cc390548ca28223031ccacb726"),
        new("wrong-fill-order.json",1381,"4ee34ccfe691485d2d65086a4bbd91bd44fdc40c1aea440bd6f159da3a7a6df1"),
        new("wrong-generation.json",1381,"f8252e419e8e3b7c300746db54a92b42592ce9e135f97cbfdd2e39b3f28b9f90"),
        new("wrong-native-index.json",1381,"b0b9ed9593e91ec8149ae1608d81838d544a946fbb883926f0c66c204924b6e9"),
        new("wrong-quote-frontier.json",1381,"45419a6aa61b6dc0d92f63380ffd18d6053f675a93ab360c6dedb410546fa128"),
    ];

    private static void CheckClosedFaults(string root)
    {
        Canonical(root);
        var codes=new List<string>();
        foreach(var role in Faults)
        {
            var raw=Read(root,role);
            bool refused=false;
            try{_=Decode(raw,1);}
            catch(Exception e) when(e is InvalidDataException or System.Text.Json.JsonException
                or FormatException or OverflowException)
            {
                refused=true;
            }
            Need(refused);
            codes.Add(role.Name);
        }
        Emit(new{kind="paperHydrationClosedCodecDiagnostics",declined=codes,
            nativeApply=0,nativeControl=0,storageWrites=0});
    }
}
