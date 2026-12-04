"""Independent raw-fixture oracle for the actual renderer's fill markers."""
from collections import Counter
from decimal import Decimal
from fractions import Fraction

LEGEND="Diamonds mark simulated buys at Ask and sells at Bid."
PREFIX="\nRecorded simulated fills"
TEST="paper:test"
OWNERS=("Momentum Watch","Range Guard")


class FillOracle:
    def __init__(self, raw, owners, plan, require):
        self.need=require
        self.cuts=raw["cuts"]
        self.counts=Counter()
        self.appearances=Counter()
        self.fills={}
        action_plan={a[0]:a for a in plan}
        actions=0
        no_mark=[]
        for n,c in enumerate(self.cuts):
            self.need(c["index"]==n and len(c["actions"])<=1,"same native quote cut")
            self.need(owners["cuts"][n][:2]==[n,c["rawQuoteSha256"]],"native owner quote identity")
            for a in c["actions"]:
                actions+=1
                self.need(a["index"]==actions,"physical ascending native action")
                p=action_plan[n+1]
                self.need((a["type"],a["id"],a["orderId"],a["units"])==(p[2],p[3],p[4],p[6]),"independently declared owner record")
                native_owner=owners["actions"][actions-1]
                self.need((native_owner["index"],native_owner["cut"],native_owner["physicalLine"],native_owner["owner"],
                           native_owner["id"],native_owner["fill"])==
                          (actions,n,n+1,("momentum","range")[p[1]],a["id"],a["fill"]),"same actual owner/action/native fill")
                f=a["fill"]
                if f is None:
                    self.need(a["outcome"]!="accepted" or a["type"]!="fill","no implicit fill")
                    no_mark.append(a["id"])
                    continue
                self.need(a["outcome"]=="accepted" and a["type"]=="fill" and c["quoteStatus"]=="ready","only accepted ready fills")
                self.need((f["id"],f["orderId"],f["units"])==(a["id"],a["orderId"],a["units"]),"accepted fill identity")
                side=f["side"]
                self.need(side in ("buy","sell") and f["price"]==c["ask" if side=="buy" else "bid"],"exact own quote side")
                self.fills[n]=(a,f,p[1])
        self.need(actions==34 and len(self.fills)==11 and len(no_mark)==23,"complete native action/fill roster")
        self.no_mark=no_mark
        pending=self.cuts[61]["working"]
        f02=self.fills[61][1]
        self.need(f02["id"]=="F02" and f02["side"]=="buy" and f02["price"]==Decimal("100.14") and
                  pending["cancelPending"] and pending["orderId"]==f02["orderId"] and pending["outstanding"]==1,
                  "exact buy at Ask while cancellation remains pending")
        c01=self.cuts[71]["actions"][0]
        self.need(c01["id"]=="C01" and c01["type"]=="confirmCancel" and c01["outcome"]=="accepted" and c01["fill"] is None
                  and self.cuts[71]["working"] is None, "confirmation releases leaves but has no marker")
        self.need(self.fills[108][1]["side"]=="sell" and self.fills[108][1]["price"]==self.cuts[108]["bid"],
                  "accepted reducing sell matches exact Bid")

    def check(self, cut, key, legacy_chart, actual_chart, marks):
        self.counts[key]+=1
        if key!=TEST:
            self.need(marks is None and actual_chart==legacy_chart,"unaltered chart-only companion")
            return
        self.need(type(marks) is list,"audited TEST renderer marker shape")
        left=max(0,cut-59)
        visible=[n for n in self.fills if left<=n<=cut]
        self.need(len(marks)==len(visible),("only marks actually visible in rolling prefix",cut))
        note=f"{PREFIX}: none visible in this 60-cut window. {LEGEND}"
        if visible:
            current=[q for q in self.cuts[left:cut+1] if q["quoteStatus"]=="ready"]
            floor=min(q["bid"] for q in current)
            ceiling=max(q["ask"] for q in current)
            if floor==ceiling:
                ceiling+=Decimal(".01")
            for got,n in zip(marks,visible,strict=True):
                a,f,owner=self.fills[n]
                q=self.cuts[n]
                self.need({k:v for k,v in got.items() if k not in ("x","y")}=={
                    "line":n+1,"sequence":q["sequence"],"price":f["price"],"actionIndices":[a["index"]],
                    "buyFills":int(f["side"]=="buy"),"sellFills":int(f["side"]=="sell"),"fillCount":1
                },("exact renderer marker binding",cut,n))
                x=Fraction(1,2) if cut==left else Fraction(n-left,cut-left)
                y=Fraction(ceiling-f["price"])/Fraction(ceiling-floor)
                self.need(abs(Fraction(got["x"])-x)<Fraction(1,10**26) and abs(Fraction(got["y"])-y)<Fraction(1,10**26),
                          ("checked logical coordinates, not screen pixels",cut,n))
                self.appearances[f["id"]]+=1
            n=visible[-1]
            a,f,owner=self.fills[n]
            side=f["side"]
            side_label="Ask" if side=="buy" else "Bid"
            note=f"{PREFIX} in this 60-cut window: {len(visible)}. {LEGEND} " \
                 f"Last visible {f['id']}, cut {n}: {OWNERS[owner]}: simulated {side} {f['units']} at {side_label} {f['price']:.2f}."
        self.need(actual_chart==legacy_chart+note,("sole intended Chart suffix",cut))
        if cut in (46,47,61,71,107,108,175,450,720):
            exact={
                46:[],47:[47],61:[47,61],71:[47,61],107:[61],108:[61,108],
                175:[124],450:[419],720:[]
            }
            self.need(visible==exact[cut],("known first/age-out/cancel/stale/terminal controls",cut,visible))
        if self.cuts[cut]["quoteStatus"]!="ready":
            self.need("Quote unavailable ("+self.cuts[cut]["quoteStatus"]+")" in actual_chart and cut not in visible,
                      ("stale quote distinct from earlier recorded fills",cut))

    def receipt(self):
        self.need(len(self.counts)==5 and set(self.counts.values())=={721},"five full projections")
        self.need(len(self.appearances)==11 and sum(self.appearances.values())==660 and
                  set(self.appearances.values())=={60},"eleven accepted fills, 60 appearances each")
        return dict(checkedCutsByKey=self.counts,appearancesByNativeFill=self.appearances,markerAppearances=660,
                    nativeAttemptCount=34,distinctAcceptedFills=11,nonFillActionIds=self.no_mark,
                    realRendererPayload=True,physicalGtkVisual=False)

