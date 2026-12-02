"""Real offline native owner + real opted-in NativeReattachFeed/current Detail; no display/devices."""
import base64, collections, csv, hashlib, json, os, pathlib, selectors, stat, struct, subprocess, sys, time
from decimal import Decimal
import runpy
ROOT = pathlib.Path(__file__).resolve(strict=True).parents[2]
here = pathlib.Path(__file__).resolve(strict=True).parent
driver = runpy.run_path(str(here / "run_offline.py"))
need = driver["need"]
driver["no_ip"]()
need(len(sys.argv) == 3 and sys.flags.isolated and sys.flags.dont_write_bytecode and not sys.flags.optimize, "Use only the private witness invocation.")
stage, dotnet = map(driver["absolute"],sys.argv[1:])
need(stage == stage.resolve(strict=True) and not stage.is_relative_to(ROOT), "Invalid private witness stage.")
driver["literal_pins"]()
lit = here / "literals"; sha = lambda b: hashlib.sha256(b).hexdigest()
def no_dupes(pairs):
 d={}
 for k,v in pairs:
  assert k not in d,k;d[k]=v
 return d
def parse(b):return json.loads(b,object_pairs_hook=no_dupes,parse_float=Decimal)
def encode(x):return (json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(",",":"))+"\n").encode()
def table(n):return list(csv.DictReader((lit/n).read_text().splitlines(),delimiter="\t"))
builds,_ = driver["regular"](stage / "build-roles.json", 48 << 10)
closed_roles = parse(builds)
need(set(closed_roles) == set(driver["RESOURCES"]), "Missing checked-in build role.")
for role, value in closed_roles.items():
 need(set(value) == {"compiler", "roles"}, "Unknown build record field.")
 for relative, item in value["roles"].items():
  p = driver["absolute"](str(stage / relative))
  need(p.is_relative_to(stage / "artifacts"), "Build receipt is not inside this role root.")
  b,s = driver["regular"](p, 16 << 20)
  need((len(b),sha(b),s.st_dev,s.st_ino) == (item["bytes"],item["sha256"],item["device"],item["inode"]),
       "A built proof role changed before admission.")
def bin_role(role):
 name = driver["RESOURCES"][role][1]
 path = driver["artifact_path"](stage,role) / (name + ".dll")
 need(str(path.relative_to(stage)) in closed_roles[role]["roles"], "A fixed child assembly was not built.")
 return path
proof,opted,ordinary,replay = [bin_role(x) for x in ("witness","opted","ordinary","replay")]
need(dotnet == dotnet.resolve(strict=True) and str(dotnet.parent) == os.environ.get("DOTNET_ROOT"),
     "The physical SDK host must agree with the closed build environment.")
out = stage / "evidence"
out.mkdir(mode=0o700)

def capture(p, secs, cap1, cap2):
 start=time.monotonic()
 with selectors.DefaultSelector() as ky:
  names={p.stdout:bytearray(),p.stderr:bytearray()}
  ky.register(p.stdout,selectors.EVENT_READ);ky.register(p.stderr,selectors.EVENT_READ)
  while ky.get_map():
   rem=secs-(time.monotonic()-start);assert rem>0,"Owned pipe EOF timeout"
   hits=ky.select(rem);assert hits,"Owned pipe silent timeout"
   for key,_ in hits:
    f=key.fileobj
    c=cap1 if f is p.stdout else cap2
    chunk=os.read(f.fileno(),min(4096,c+1-len(names[f])))
    if not chunk:ky.unregister(f);continue
    names[f]+=chunk;assert len(names[f])<=c,"Owned pipe cap exceeded"
  rc=p.wait(timeout=max(.1,secs-(time.monotonic()-start)))
  return rc,bytes(names[p.stdout]),bytes(names[p.stderr])

def physical(case,argv,cap1,cap2,seconds):
 # Use the same audited physical driver for the three real producer children.
 b,err=driver["owned_process"](argv,case,out,dict(os.environ),seconds,(cap1,cap2))
 return 0,b,err

def exact_inputs(label, role_names):
 # Captured from the four compiled-in independent pins immediately before
 # each real child, never from that child's output or an earlier capture.
 bindings=driver["fixture_bindings"](role_names)
 driver["dump"](out/(label+"-input-bindings.json"),{
     "invocation":label,"physicalDistinctRoles":len(role_names),
     "dependencies":[dict(role=n,**bindings[n]) for n in role_names]})
 assert len({v["path"] for v in bindings.values()})==len(role_names)
 return [pathlib.Path(bindings[n]["path"]) for n in role_names]

name="generated-rule-report"
quotes,scenario,policy,receipts=exact_inputs(name,driver["SAME_RUN_REPORT_ROLES"])
cmd=[dotnet,replay,"synthetic-same-run-paper",quotes,scenario,policy,receipts,"recorded"]
rc,report_bytes,err=physical(name,cmd,12*1024,1024,12)
report=out/name/"stdout"
assert rc==0 and not err and len(report_bytes)==11441
assert sha(report_bytes)=="31251cfbc37b20ac2bd8b380b16427a8f5fc246eec4169540d4065e18a7a8619"
assert report.read_bytes()==report_bytes

captured={}
for label in ("physical-native-control","physical-native-advice"):
 quotes,scenario,policy=exact_inputs(label,driver["SNAPSHOT_PIPE_ROLES"])
 native_args=[dotnet,replay,"snapshot-pipe",quotes,"--scenario",scenario,"--policy",policy,"--max-quote-age-ms","250"]
 rc,b,e=physical(label,native_args,4096,256,12)
 assert rc==0 and len(b)==3175 and sha(b)=="0a2b77bb1b03e5097d1aecd4df2afe53be953cbfa2871424ead95572388c43a5"
 assert len(e)==118 and sha(e)=="bfa0aebfba79664c714f64965855c4ba629e48ba2e348db376e04d6dd26e79a8"
 captured[label]=b,e
assert captured["physical-native-control"]==captured["physical-native-advice"]

frames={}; native_data={}
expected=(lit/"native-framing-expected.tsv").read_text().splitlines()[:5]
blob=captured["physical-native-advice"][0]
for row in expected:
 rev,size,pref,wireh,snaph,complete,held,reserved,potential,work,aid,disp,rule=row.split("\t");rev=int(rev)
 n,=struct.unpack(">I",blob[:4]);assert n==int(size) and len(blob)>=n+4
 raw,blob=blob[:n+4],blob[n+4:];assert len(raw)==int(pref) and sha(raw)==wireh
 body=parse(raw[4:]); q=body["snapshot"]; state=q["state"]
 assert body["snapshotSha256"]==snaph and q["revision"]==rev and str(state["complete"])==complete
 assert [state[k] for k in ("heldUnits","contingentBuyUnits","potentialUnits","workingOrderId")]==[int(held),int(reserved),int(potential),None if work=="-" else work]
 assert (state.get("lastAction") or {}).get("id","-")==aid and (state.get("lastAction") or {}).get("outcome","-")==disp
 frames[rev]=raw;native_data[rev]=body
assert not blob and set(frames)=={0,1,2,3,4}

for label,app,need in (("ordinary-role",ordinary,[]),("opted-role",opted,["ShadowAdvisoryMailbox","ShadowBinding","ShadowTicket","ShadowView"])):
 status,b,err=physical(label,[dotnet,proof,app,"shape"],512,512,9)
 assert status==0 and not err and parse(b)==need,(label,status,b,err)

schedule=table("schedule.tsv");oracle=table("oracle.tsv")
assert len(schedule)==len(oracle)==78
assert [(s["case"],s["line"]) for s in schedule]==[(o["case"],o["line"]) for o in oracle]
common={n:table(n) for n in ("wrong-field-and-malformed.tsv","malformed-roles.tsv","display-literals.tsv")}
wording={r["status"]:r["summary"] for r in common["display-literals.tsv"]}
wrong={r["role"]:r for r in common["wrong-field-and-malformed.tsv"]}
scopes={}
names=("owner","attachment","generation","run","epoch","revision","snapshotSha256","strategy","strategySha256","requestId","issueTick","deadline")
for t in ("A1","A2","A3","B2"):
 b=(lit/f"scope-{t}.lf").read_bytes();raw=b.decode().splitlines()
 assert b.endswith(b"\n") and len(raw)==13 and raw[0]=="egm-private-shadow-advisory-ticket-v1"
 attrs={k:int(s) if k in ("generation","revision","issueTick","deadline") else s for k,s in zip(names,raw[1:],strict=True)}
 assert attrs["requestId"]==t and attrs["snapshotSha256"]==native_data[attrs["revision"]]["snapshotSha256"]
 scopes[t]=(attrs,sha(b))
labels=("Target first","Stop first","Neither by cutoff")
ids=("targetFirst","stopFirst","neitherByCutoff")

class Lines:
 def __init__(self,p):self.p=p;self.pending=b"";self.captured=b""
 def get(self,seconds=8):
  e=time.monotonic()+seconds
  while b"\n" not in self.pending:
   assert len(self.pending)<32768 and time.monotonic()<e,(self.p.pid,self.p.poll())
   with selectors.DefaultSelector() as sel:
    sel.register(self.p.stdout,selectors.EVENT_READ);hits=sel.select(max(0,e-time.monotonic()))
   assert hits,("Witness line timeout",self.p.pid)
   b=os.read(self.p.stdout.fileno(),4096);assert b,("Expected native witness line",self.p.poll(),self.pending)
   self.pending+=b
  b,self.pending=self.pending.split(b"\n",1)
  self.captured+=b+b"\n"
  assert len(self.captured)<=256*1024
  return parse(b)

def select_cases():
 groups=collections.defaultdict(list)
 for a,b in zip(schedule,oracle,strict=True):groups[a["case"]].append((a,b))
 for k,steps in groups.items():
  if k=="corrupt-role-template":
   for item in common["malformed-roles.tsv"]:yield "malformed-"+item["role"],steps,item
  else:yield k,steps,None

def make_pipes():
 vals=[os.pipe() for _ in range(3)]
 return tuple((os.fdopen(a,"rb",buffering=0),os.fdopen(b,"wb",buffering=0)) for a,b in vals)
def allwrite(f,b):
 assert f.write(b)==len(b)
def view_baseline(row):
 return encode(dict(actual=row["actual"],native=row["native"],rule=row["rule"],end=row["endReason"]))
def outcome_view(row):
 return [row[k] for k in ("status","rows","receipts","decodes","time","actual","native","rule","summary","technical")]
arms={}
positive=zeroes=0
for case,steps,malformed in select_cases():
 here=out/case;here.mkdir(mode=0o700)
 pairs=make_pipes();fd0,w0=pairs[0];fd1,w1=pairs[1];ctrl,wc=pairs[2]
 argv=[dotnet,proof,opted,str(fd0.fileno()),str(fd1.fileno()),str(ctrl.fileno()),report]
 start=time.monotonic_ns()
 p=subprocess.Popen(list(map(str,argv)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                    pass_fds=(fd0.fileno(),fd1.fileno(),ctrl.fileno()))
 for f in (fd0,fd1,ctrl):f.close()
 got=Lines(p);rows=[];steps_sent=[]
 try:
  observer=0;previous=None
  for a,b in steps:
   edge=a["edge"];t=int(a["tick"])
   cmd={"edge":edge,"tick":t}
   if edge in ("owner-r1","owner-r2","owner-r3","owner-r4","owner-repeat-r1"):
    index=1 if edge=="owner-repeat-r1" else int(edge[-1])
    allwrite(w0 if observer==0 else w1,frames[index])
   elif edge=="owner-eof":(w0 if observer==0 else w1).close()
   elif edge=="arm-replacement":
    assert w0.closed and observer==0;observer=1
   elif edge in ("issue","offer"):
    token=a["binding"].split("-")[0]; spec,digest=scopes[token]
    cmd["token"]=token
    if edge=="issue":cmd["deadline"]=spec["deadline"];assert t==spec["issueTick"]
    else:
     claim=spec.copy()
     if a["binding"]!=token:
      mutation=wrong[a["binding"]];k=mutation["field"];value=mutation["value"]
      claim[k]=int(value) if isinstance(claim[k],int) else value
     raw=(lit/(malformed["role"] if a["body"].startswith("@") else a["body"])).read_bytes()
     cmd["claim"]=[claim[k] for k in names];cmd["raw"]=base64.b64encode(raw).decode()
   allwrite(wc,encode(cmd));steps_sent.append(cmd)
   x=got.get();rows.append(x); assert x["status"]==b["status"],(case,a,x["status"],b["status"])
   assert x["receipts"]==int(b["currentReceiptConsumptions"]),(case,a,x["receipts"],b)
   numeric=b["actualInnerDecodes"]; dec=int(malformed["actualInnerDecodes"] if numeric.startswith("@") else numeric)
   assert x["decodes"]==dec,(case,a,x["decodes"],b)
   rev=None if b["nativeRev"]=="-" else int(b["nativeRev"])
   expected_status="noSnapshot" if b["nativeCursor"]=="waiting" else b["nativeCursor"]
   native=x["actual"]["cursor"];assert native["status"]==expected_status and native["revision"]==rev,(case,a,native,b)
   if rev is None:assert x["actual"]["state"] is None
   else:
    prior=native_data[rev]
    assert native["snapshotSha256"]==prior["snapshotSha256"]
    assert x["actual"]["state"]==prior["snapshot"]["state"]
    assert (native["runId"],native["epoch"])==(prior["snapshot"]["runId"],prior["snapshot"]["epoch"])
   rule=b["nativeRule"]
   if rule=="-":assert x["rule"] is None,(case,a,x["rule"])
   elif rule=="notEvaluated":
    assert x["rule"]["percent"] is None and x["rule"]["disposition"]=="Not evaluated",(case,a,x["rule"])
   else:
    assert x["rule"]["percent"]==int(rule) and x["rule"]["disposition"]=={"0":"Block","100":"Pass"}[rule],(case,a,x["rule"])
   bars=x["rows"]
   wanted=[] if b["barsPpm"]=="-" else list(map(int,b["barsPpm"].split(",")))
   assert len(bars)==len(wanted) and [r["probabilityPpm"] for r in bars]==wanted
   assert all([r["label"],r["id"]]==[labels[i],ids[i]] and Decimal(r["percent"])==Decimal(wanted[i])/10000 and
              Decimal(r["barFraction"])==Decimal(wanted[i])/1000000 for i,r in enumerate(bars))
   formatted=[((f"{Decimal(k)/10000:.4f}").rstrip("0").rstrip(".") or "0")+"%" for k in wanted]
   assert [r["barText"] for r in bars]==formatted
   assert not x["native"]["controlsAvailable"]
   basetext=next(k["body"] for k in x["native"]["initialWindows"] if k["role"]=="detail")
   assert x["summary"]==wording[x["status"]] and x["technical"]==basetext+"\n\n"+x["summary"]+(
       "\n"+"\n".join(r["label"]+": "+r["barText"] for r in bars) if bars else "")
   if edge=="issue":assert x["ticketHash"]==digest
   else:assert x["ticketHash"] is None
   # Discriminating stale-no-op and owner clock gating. Same raw/current state.
   bool_same=previous is not None and x["status"]==previous["status"] and x["receipts"]==previous["receipts"]
   if edge=="offer" and bool_same:
    assert outcome_view(x)==outcome_view(previous),(case,a,previous["time"],x["time"])
   if edge!="offer" or not bool_same:observer_clock=t
   if edge=="offer" and previous is not None and bool_same:assert x["time"]==previous["time"]
   else:assert x["time"]==t,(case,a,x["time"])
   if bars and (previous is None or not bool_same):positive+=1;zeroes+=sum(v==0 for v in wanted)
   previous=x
  wc.close()
  rc,ret,err=capture(p,10,4096,8192)
  (here/"stdout").write_bytes(got.captured+got.pending+ret);(here/"stderr").write_bytes(err)
  (here/"terminal").write_bytes(encode(dict(argv=list(map(str,argv)),pid=p.pid,wait=rc,stdoutEOF=True,stderrEOF=True,
                       stdoutN=len(got.captured+got.pending+ret),stdoutSha256=sha(got.captured+got.pending+ret),
                       stderrN=len(err),stderrSha256=sha(err),startMono=start,endMono=time.monotonic_ns())))
  assert rc==0 and not err and not ret and not got.pending,(case,rc,ret,err)
  arms[case]=rows
 finally:
  if p.poll() is None:
   p.kill();p.wait(timeout=5)
   spareout=p.stdout.read();spareerr=p.stderr.read()
   (here/"interrupted-output").write_bytes(got.captured+got.pending+spareout)
   (here/"interrupted-stderr").write_bytes(spareerr)
   (here/"interrupted-status").write_bytes(encode(dict(argv=list(map(str,argv)),pid=p.pid,wait=p.returncode)))
  for f in (w0,w1,wc):
   if not f.closed:f.close()
  (here/"exact-sent.jsonl").write_bytes(b"".join(encode(r) for r in steps_sent))

assert len(arms)==14 and sum(map(len,arms.values()))==108
assert positive==7 and zeroes==5,(positive,zeroes)
for n,j in zip((0,1,16,21,24,25),range(6),strict=True):
 assert view_baseline(arms["main"][n])==view_baseline(arms["no-advice"][j]),n

# The existing application entry point, unchanged apart from compile inclusion
# of the new internal class, must retain the exact old headless wire.
def old_route(label,app):
 here=out/label;here.mkdir(mode=0o700)
 (f0,w0),(f1,w1),(c,wc)=make_pipes();c.close();wc.close()
 h=native_data[1]["snapshot"]
 cmd=[dotnet,app,"--native-advisory-reattach-plan",h["runId"],h["epoch"],str(f0.fileno()),str(f1.fileno()),report]
 start=time.monotonic_ns();child=subprocess.Popen(list(map(str,cmd)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,pass_fds=(f0.fileno(),f1.fileno()))
 f0.close();f1.close()
 line=Lines(child)
 try:
  def wait(stage,rev):
   x=line.get();assert x["stage"]==stage and x["plan"]["cursor"]["revision"]==rev,(label,stage,x)
   return x
  wait("initial",None)
  allwrite(w0,frames[1]);wait("update",1)
  w0.close();wait("end",1);wait("armed",1)
  for i in (2,3,4):allwrite(w1,frames[i]);wait("update",i)
  w1.close();wait("end",4)
  rc,ret,err=capture(child,9,4096,8192)
  actual=line.captured+line.pending+ret
  (here/"stdout").write_bytes(actual);(here/"stderr").write_bytes(err)
  (here/"terminal").write_bytes(encode(dict(argv=list(map(str,cmd)),pid=child.pid,wait=rc,stdoutEOF=True,stderrEOF=True,
                       stdoutN=len(actual),stdoutSha256=sha(actual),stderrN=len(err),stderrSha256=sha(err),startMono=start,endMono=time.monotonic_ns())))
  assert rc==0 and not line.pending and not ret and not err,(label,rc,ret,err)
  return actual
 finally:
  if child.poll() is None:child.kill();child.wait(timeout=5)
  for f in (w0,w1):
   if not f.closed:f.close()
prior=old_route("existing-ordinary-route",ordinary)
now=old_route("existing-opted-route",opted)
assert now==prior,(sha(now),sha(prior))
assert sha(prior)=="487868265d9f3b37fea1a51aa329f3178aaea0f7dde13996c2ae27723766c9ff"
summary={"nativeOwners":2,"freshRuleReportSha256":sha(report_bytes),"nativeFramedOutputSha256":sha(captured["physical-native-advice"][0]),"cases":14,"authoredRows":108,
         "actualNonemptyTransitions":positive,"actualVisibleZeroes":zeroes,"oldRouteSha256":sha(prior),
         "ordinaryRoleDoesNotHaveShadowTypes":True,"testNoDefaultAdvice":True,"paperPlanAndNativeRulesByteEqual":True}
(out/"actual-bounded-shadow-summary.json").write_bytes(encode(summary))
print(json.dumps(summary,sort_keys=True),flush=True)
