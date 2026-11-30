namespace Egm.Omarchy.Preview;

internal sealed class StrategyNotifications
{
    internal sealed record Notice(string Key,int Cut,int Ordinal,string Kind,string EvidenceId,string? Owner,string Body);
    internal sealed class Display
    {
        private readonly HashSet<string> keys;
        internal StrategyNotifications Source { get; }
        internal Display(StrategyNotifications source,IEnumerable<Notice> prefix)
        {
            Source=source;keys=new(prefix.Select(n=>n.Key),StringComparer.Ordinal);
        }
        internal bool Contains(string key)=>keys.Contains(key);
    }
    internal sealed record Shown(Notice Notice,bool Read);

    private readonly Notice[] all;
    private readonly HashSet<string> read=new(StringComparer.Ordinal);

    internal StrategyNotifications(IEnumerable<Notice> initial)
    {
        all=initial.OrderByDescending(n=>n.Cut).ThenByDescending(n=>n.Ordinal).ToArray();
        if(all.Length!=9 || all.Select(n=>n.Key).Distinct(StringComparer.Ordinal).Count()!=9 ||
           all.Any(n=>n.Cut is <0 or >15 || n.Body.Length>380) ||
           all.Select(n=>(n.Cut,n.Ordinal)).Distinct().Count()!=9)
            throw new InvalidDataException("Expected the exact bounded native notice stream.");
    }

    internal string[] SlotIds()=>all.Select(n=>n.Key).ToArray();
    internal int Unread(int cursor)=>all.Count(n=>n.Cut<=cursor && !read.Contains(n.Key));
    internal Display Open(int cursor)=>new(this,all.Where(n=>n.Cut<=cursor));
    internal Shown[] Items(Display? snapshot,int cursor)=>snapshot is not null && ReferenceEquals(snapshot.Source,this)
        ? all.Where(n=>n.Cut<=cursor && snapshot.Contains(n.Key)).Select(n=>new Shown(n,read.Contains(n.Key))).ToArray()
        : [];
    internal void Mark(Display? snapshot,int cursor,string key)
    {
        var found=Items(snapshot,cursor).SingleOrDefault(n=>n.Notice.Key==key);
        if(found is not null) read.Add(found.Notice.Key);
    }
    internal void MarkAll(Display? snapshot,int cursor)
    {
        foreach(var shown in Items(snapshot,cursor)) read.Add(shown.Notice.Key);
    }
}
