"""Private controlled native GTK Detail proof; no provider, device or packaging."""
import base64, collections, csv, hashlib, json, os, pathlib, re, runpy, selectors, stat, struct, subprocess, sys, time
from decimal import Decimal

HERE=pathlib.Path(__file__).resolve(strict=True).parent
ROOT=HERE.parents[1]
OLD=HERE.parent/"shadow_advisory"
api=runpy.run_path(str(OLD/"run_offline.py"))
need=api["need"]; regular=api["regular"]; absolute=api["absolute"]; dump=api["dump"]
sha=lambda b:hashlib.sha256(b).hexdigest()
CORE="Egm.Omarchy.Preview"
SYMBOL="EGM_SHADOW_ADVISORY_EVIDENCE"
PIN="7c58ede87030396775a74f1f8b3c657dee9b8258c211dcb8483ee1f4ef3f7512"
GTK_ABI="017ecddf138580999cf9d14a4b3099de6c00404f45894dc741e90b2b14038875"
HEADLESS="a56c549244b9d0c9b9c649c25ab2fef2a454abfc89d8248adee1e693abb6d039"
LEGACY_STATUS="487868265d9f3b37fea1a51aa329f3178aaea0f7dde13996c2ae27723766c9ff"
native={"created-rule-report":"generated-rule-report","native-control":"physical-native-control",
        "native-advice":"physical-native-advice","old-default-opted-advisory-cli":"existing-ordinary-route"}

def put(p,data):
    with p.open("xb") as f:f.write(data)
def lit():
    b=regular(HERE/"literal-role-pins.sha256",2048)[0];assert sha(b)==PIN
    rows=re.findall(rb"([0-9a-f]{64})  ([a-z.-]{1,36})\n",b)
    assert len(rows)==6 and b"".join(h+b"  "+n+b"\n" for h,n in rows)==b
    literals=HERE/"literals"
    assert set(p.name for p in literals.iterdir())=={n.decode() for _,n in rows}
    result={}
    for h,n0 in rows:
        n=n0.decode();data=regular(literals/n,8192)[0];assert sha(data)==h.decode()
        result[n]=data
    return result
def as_table(raw):return list(csv.DictReader(raw.decode().splitlines(),delimiter="\t"))
def read_exact(p,h,cap=1<<20):
    data=regular(p,cap)[0];assert sha(data)==h,p;return data

def inspect_graph(stage,folder,name,targets,private):
    log=regular(stage/(name+"-build-msbuild.log"),32<<20)[0].decode("utf-8")
    records={}
    for found in re.finditer(r'Task "Csc" \(TaskId:(\d+)\)',log):
        end=log.index(f'Done executing task "Csc". (TaskId:{found[1]})',found.end())
        block=log[found.start():end]
        output=pathlib.Path(next(s for s in block.splitlines() if "Task Parameter:OutputAssembly=" in s).split("=",1)[1].rsplit(" (TaskId:",1)[0])
        unit=output.stem
        assert unit in targets and unit not in records and output==folder/"obj"/unit/"release"/(unit+".dll")
        define=next(s for s in block.splitlines() if "Task Parameter:DefineConstants=" in s)
        command=next(s.strip() for s in block.splitlines() if re.search(r"/csc(?:\.dll)? ",s) and " /reference:" in s)
        enabled=private and unit==CORE
        for n in ("ShadowAdvisoryMailbox.cs","NativeShadowDetailSession.cs",SYMBOL):
            assert (n in command)==enabled,(unit,n)
        assert (SYMBOL in define)==enabled
        projects=[x for x in re.findall(r'/reference:(?:"([^"]+)"|(\S+))',command) if any("Egm." in r for r in x)]
        if unit in (CORE,"Egm.Replay"):
            want=folder/"obj"/"Egm.Snapshot"/"release"/"ref"/"Egm.Snapshot.dll"
            assert [a or b for a,b in projects]==[str(want)]
        else:assert not projects
        records[unit]=dict(define=define.strip(),argvSha256=sha(command.encode()),actualPrivate=enabled)
    assert set(records)==set(targets)
    assets=set(folder.rglob("project.assets.json"))
    assert assets=={folder/"obj"/n/"project.assets.json" for n in targets}
    files={}
    for path in assets:
        r=json.loads(regular(path,2<<20)[0])["project"]["restore"]
        assert pathlib.Path(r["outputPath"].rstrip("/"))==path.parent
    primary=targets[0]; directory=folder/"bin"/primary/"release"
    managed=[primary+".dll",primary+".deps.json",primary+".runtimeconfig.json"]
    if "Egm.Snapshot" in targets:managed.append("Egm.Snapshot.dll")
    for p in sorted([*(directory/n for n in managed),*assets]):
        data,st=regular(p,1_048_575 if p.name==CORE+".dll" else 2<<20)
        files[str(p)]={"size":len(data),"sha256":sha(data),"device":st.st_dev,"inode":st.st_ino}
    return directory/(primary+".dll"),dict(compiler=records,files=files)

def extra_build(dotnet,run,env,root,name,project,flag):
    folder=run/name; log=run/(name+"-build-msbuild.log")
    opts=[f"-p:ArtifactsPath={folder}","-p:UseArtifactsOutput=true","-m:1","-nr:false",*flag]
    owned=api["owned_process"]
    b,e=owned([dotnet,"restore",project,"--configfile",root/"NuGet.Config",
        "-p:NuGetAudit=false","-p:RestoreIgnoreFailedSources=false",*opts],name+"-restore",run,env,40,(1<<20,65536))
    assert b and not e
    b,e=owned([dotnet,"build",project,"-c","Release","--no-restore","-p:UseSharedCompilation=false",
        "--warnaserror",*opts,"-fl",f"-flp:LogFile={log};Verbosity=diagnostic"],name+"-build",run,env,65,(1<<20,65536))
    assert b"Build succeeded." in b and not e
    return folder

class PipeView:
    def __init__(self,process,limit):
        self.p=process;self.until=time.monotonic()+limit
        self.s=selectors.DefaultSelector()
        self.raw=[bytearray(),bytearray()];self.offset=0;self.eof=[False,False]
        for k,x in enumerate((process.stdout,process.stderr)):
            os.set_blocking(x.fileno(),False);self.s.register(x,selectors.EVENT_READ,k)
    def read(self,deadline):
        rem=deadline-time.monotonic();assert rem>0,"owned deadline"
        hits=self.s.select(rem);assert hits,"owned response timeout"
        for item,_ in hits:
            k=item.data;cap=(256<<10,16<<10)[k]
            b=os.read(item.fileobj.fileno(),min(16384,cap+1-len(self.raw[k])))
            if b:
                self.raw[k]+=b;assert len(self.raw[k])<=cap
            else:self.eof[k]=True;self.s.unregister(item.fileobj)
    def line(self):
        until=min(self.until,time.monotonic()+4)
        while True:
            end=self.raw[0].find(b"\n",self.offset)
            if end>=0:
                result=bytes(self.raw[0][self.offset:end]).decode();self.offset=end+1;return result
            assert not self.eof[0],"owned EOF before final command"
            self.read(until)
    def done(self,directory,argv,fail=False):
        if fail and self.p.poll() is None:self.p.kill()
        end=time.monotonic()+5 if fail else self.until
        rc=None
        try:
            while self.s.get_map():self.read(end)
            rc=self.p.wait(timeout=max(.01,end-time.monotonic()))
        finally:
            self.s.close();self.p.stdout.close();self.p.stderr.close()
            for k,n in enumerate(("stdout","stderr")):put(directory/n,self.raw[k])
            dump(directory/"terminal.json",dict(argv=list(map(str,argv)),pid=self.p.pid,wait=rc,
                stdoutEOF=self.eof[0],stderrEOF=self.eof[1],stdoutBytes=len(self.raw[0]),stderrBytes=len(self.raw[1]),
                stdoutSha256=sha(self.raw[0]),stderrSha256=sha(self.raw[1]),failure=fail))
        if not fail:assert all(self.eof) and rc==0 and not self.raw[1] and self.offset==len(self.raw[0])

def check_owner_output(stage,roles):
    streams={}
    for x in roles:
        role=x["role"];d=stage/"evidence"/native[role]
        b,e=(regular(d/"stdout",65536)[0],(d/"stderr").read_bytes())
        f=d/("terminal" if role.startswith("old-") else "terminal.json")
        term=json.loads(f.read_bytes())
        assert term["wait"]==0 and term["stdoutEOF"] is term["stderrEOF"] is True
        assert len(b)==int(x["holdBytes"]) and sha(b)==term["stdoutSha256"]==x["holdSha256"]
        assert sha(e)==term["stderrSha256"]
        if x["eofWaitStderr"].endswith(":empty"):assert e==b""
        else:assert len(e)==118 and sha(e)==x["eofWaitStderr"].rsplit(":",1)[1]
        streams[role]=b
        if not role.startswith("old-"):
            name=native[role]; p=stage/"evidence"/(name+"-input-bindings.json")
            check=json.loads(regular(p,8192)[0])
            expected=api["SAME_RUN_REPORT_ROLES"] if role.startswith("created") else api["SNAPSHOT_PIPE_ROLES"]
            assert check["physicalDistinctRoles"]==len(expected)
            assert check["dependencies"]==[dict(role=n,**r) for n,r in api["fixture_bindings"](expected).items()]
    assert streams["native-control"]==streams["native-advice"]
    b,e=(stage/"evidence"/"existing-opted-route"/"stdout").read_bytes(),(stage/"evidence"/"existing-opted-route"/"stderr").read_bytes()
    t=json.loads((stage/"evidence"/"existing-opted-route"/"terminal").read_bytes())
    assert t["wait"]==0 and t["stdoutEOF"] is t["stderrEOF"] is True and not e and b==streams["old-default-opted-advisory-cli"]
    table=read_exact(OLD/"literals"/"native-framing-expected.tsv",
                     "ee31084af9dc0c84442da9034c10504955bdc0377e8bdcc29d9452c4ed7de880").decode().splitlines()
    assert len(table)==7
    assert table[5].split("\t")==["expected-stdout","3175",sha(streams["native-advice"])]
    assert table[6].split("\t",3)[:3]==["expected-stderr","118",
        "bfa0aebfba79664c714f64965855c4ba629e48ba2e348db376e04d6dd26e79a8"]
    table=table[:5]
    data=streams["native-advice"];frames={};models={}
    for row in table:
        rev,nb,length,digest,hash_,*_=row.split("\t");n,=struct.unpack(">I",data[:4])
        assert n==int(nb) and n+4==int(length)<=2048
        raw,data=data[:n+4],data[n+4:]
        model=json.loads(raw[4:]);assert sha(raw)==digest and model["snapshotSha256"]==hash_
        assert model["snapshot"]["revision"]==int(rev)
        frames[int(rev)]=raw;models[int(rev)]=model
    assert not data and set(frames)=={0,1,2,3,4}
    return frames,models

def set_palette(d,palette,blobs,env,abi):
    d.mkdir(mode=0o700);home=d/"home";home.mkdir(mode=0o700)
    theme=home/".local"/"state"/"omarchy"/"current"/"theme"/"colors.toml"
    theme.parent.mkdir(mode=0o700,parents=True)
    put(theme,blobs[f"palette-{palette}.toml"])
    values=dict(x.split(" = ",1) for x in theme.read_text().splitlines())
    return dict(env,HOME=str(home),XDG_RUNTIME_DIR=str(d),WAYLAND_DISPLAY="controlled-shadow-detail",
                LD_LIBRARY_PATH=str(abi),EGM_CAIRO_THEME_CASE=palette,
                EGM_TEST_OMARCHY_PROVIDER_TRACE=str(d/"styles.log")),values

def gui(d,row,plan,blobs,env,abi,app,witness,dotnet,report,frames,models,ordinary=False):
    scene=row["scenario"]; palette=row["nativePalette"]
    gui_env,theme=set_palette(d,palette,blobs,env,abi)
    roles=[os.pipe() for _ in range(4)] # actual native/start, native/replacement, authored and GTK
    rr=[x[0] for x in roles]; ww=[x[1] for x in roles]
    if ordinary:
        run=models[1]["snapshot"]["runId"];epoch=models[1]["snapshot"]["epoch"]
        args=[dotnet,app,"--gtk-local-advisory-reattach",run,epoch,str(rr[0]),str(rr[1]),report]
    else:args=[dotnet,witness,app,*map(str,rr[:3]),report]
    gui_env["EGM_GTK_ABI_CONTROL_FD"]=str(rr[3])
    proc=subprocess.Popen(list(map(str,args)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          env=gui_env,cwd=d,pass_fds=tuple(rr))
    for r in rr:os.close(r)
    own=PipeView(proc,15); count=0; completed=False; attempted_terminal=False
    step_log=[]; idx=2; initial_index=2
    last_layout=None; latest_native=0; last_counts=(0,0)
    def close_write(i):
        if ww[i] is not None:os.close(ww[i]);ww[i]=None
    def write(i,b):
        assert len(b)<=2048 and os.write(ww[i],b)==len(b)
    def cmd(s):
        nonlocal count
        count+=1
        assert count<=int(row["maxGtkCommands"]) and len(s)<100
        write(3,(s+"\n").encode())
        got=[]
        while (line:=own.line())!="done":
            got.append(line);assert len(got)<64
        return got
    def read_view():
        kind={}
        for s in cmd("layout"):
            tag,j,*z=s.split(":")
            if tag=="plain":assert not z; continue
            assert tag=="viewport"
            handle,num,text=z;kind[int(j)]=(int(handle),int(num),bytes.fromhex(text).decode())
        return kind
    def body():
        open_={}; dead={}
        for s in cmd("dump"):
            tag,j,on,writes,presents,title,text=s.split(":")
            assert tag=="view"; item=(int(writes),int(presents),bytes.fromhex(title).decode(),bytes.fromhex(text).decode())
            (open_ if on=="1" else dead)[int(j)]=item
        return open_,dead
    def bars(i,values):
        result=[]
        for s in cmd("bars"):
            tag,j,slot,c,b,no_c,no_b,show,fraction,caption,text=s.split(":")
            assert tag=="row" and int(j)>=2
            if int(j)!=i:continue
            where=int(slot);assert where==len(result) and no_c==no_b=="1"
            cap,txt=bytes.fromhex(caption).decode(),bytes.fromhex(text).decode()
            want=values[where]
            if want=="-": assert c==b==show=="0" and not cap and not txt and Decimal(fraction)==0
            else:
                assert c==b==show=="1" and txt==want and Decimal(fraction)==Decimal(want[:-1])/100
                if where<3 and not ordinary:assert cap==names[where]
                if where==3:assert cap=="Unit cap · "+("Block" if want=="0%" else "Pass")
            result.append((where,c,show,fraction,cap,txt))
        assert len(result)==4
        return result
    words={x["role"]:x["value"] for x in as_table(blobs["ui-literals.tsv"])}
    status={x["status"]:x["summary"] for x in as_table((OLD/"literals"/"display-literals.tsv").read_bytes())}
    names=[words[q] for q in ("targetFirst","stopFirst","neitherByCutoff")]
    def event(x):
        nonlocal latest_native,last_counts
        edge=x["fixtureEdge"];t=int(x["tick"]);e=dict(edge=edge,tick=t)
        if edge in ("owner-r1","owner-r2","owner-r3","owner-r4"):write(0,frames[int(edge[-1])])
        elif edge=="owner-eof":close_write(0)
        elif edge.startswith("issue") or "A1" in edge or "A3" in edge or "A2" in edge:
            ident=re.search(r"A[123]",edge)[0]
            raw=(OLD/"literals"/f"scope-{ident}.lf").read_bytes(); scope=raw.decode().splitlines()[1:]
            assert len(scope)==12 and scope[9]==ident
            for n in (2,5,10,11):scope[n]=int(scope[n])
            if edge.startswith("issue"):
                assert scope[10]==t
                e.update(digest=sha(raw),deadline=scope[11])
            else:
                if edge.endswith("wrong-owner"):scope[0]="different-owner"
                n=("receipt-bad-duplicate-key.json" if edge.endswith("wrong-owner") else
                    "receipt-bad-extra.json" if edge.startswith("repeat-corrupt") else f"receipt-{ident}.json")
                payload=(OLD/"literals"/n).read_bytes();e.update(ticket=ident,scope=scope,body=base64.b64encode(payload).decode())
        write(2,(json.dumps(e,separators=(",",":"))+"\n").encode())
        ack=own.line();assert ack.startswith("fixture-event:"),ack
        y=json.loads(ack.removeprefix("fixture-event:"))
        expected_rev=int(x["expectedNativeRev"])
        assert y["edge"]==edge and y["revision"]==expected_rev and y["status"]==x["expectedStatus"]
        if edge.startswith("owner-"): assert y["nativeVersion"]>latest_native
        else: assert y["nativeVersion"]==latest_native
        latest_native=y["nativeVersion"]
        if x["controlledPaintProof"]=="tick-no-rewrite":assert (y["receipts"],y["decodes"])==last_counts
        last_counts=(y["receipts"],y["decodes"])
        assert y["cursor"]["snapshotSha256"]==models[expected_rev]["snapshotSha256"] and y["state"]==models[expected_rev]["snapshot"]["state"]
        assert (y["end"]=="endOfStream")== (x["expectedStatus"]=="inputEnded")
        return y

    try:
        assert [own.line() for _ in range(4)]==["backend:wayland","init","timer-install:50","ready"]
        if ordinary:
            write(0,frames[1])
            for _ in range(8):
                assert not cmd("tick")
                q=read_view()[idx]
                if "Current · r1" in q[2]: break
                time.sleep(.01)
            else:raise AssertionError("standard real GTK did not reach its native fixture")
            assert q[2]=="Offline synthetic paper\nCurrent · r1 · action 1\nAuthored forecast · binary paper rule"
            bars(idx,("50%","50%","0%","0%"))
        else:
            handles=set()
            for x in plan:
                proof=x["controlledPaintProof"]; edge=x["fixtureEdge"]
                v=None
                if edge=="close-detail":
                    assert not cmd(f"close {idx}") and not read_view()
                    assert idx not in body()[0];last_layout=None
                    step_log.append(dict(step=x["step"],closed=idx));continue
                if edge in ("open-detail","present-open-detail"):
                    if edge=="open-detail":idx=4
                    assert not cmd("activate 0 Detail")
                elif edge!="gtk-owned-start":
                    v=event(x)
                    if proof!="closed-no-tick":assert not cmd("tick")
                if proof=="closed-no-tick":
                    assert not read_view() and idx not in body()[0]
                    step_log.append(dict(step=x["step"],closed=idx,native=v));continue
                observed=read_view();assert set(observed)=={idx}
                view=observed[idx]
                expect="\n".join((words["heading"],words["scope"],status[x["expectedStatus"]],
                                     words["unavailableRule" if x["expectedRule"]=="unavailable" else x["expectedRule"]]))
                assert view[2]==expect
                barseq=x["optionValues"].split(",") if x["optionValues"]!="-" else ["-"]*3
                raw=bars(idx,(*barseq,x["ruleBar"]))
                # Two absent plans intentionally live across the same revision; verify no stale text in the current native viewport.
                if edge in ("open-detail","gtk-owned-start"):
                    assert view[0]>0 and view[0] not in handles and view[1]==1
                    handles.add(view[0])
                elif proof in ("tick-no-rewrite","menu-no-rewrite"):
                    assert view==last_layout
                if x["expectedStatus"]!="observedSyntheticWeights":
                    current=body()[0][idx][3]
                    if x["expectedStatus"]=="expired":assert status["expired"] in current
                    assert all(n+": " not in current for n in names)
                step_log.append(dict(step=x["step"],native=v,viewport=view,bars=raw))
                last_layout=view
        assert not cmd("close 0");assert not cmd("close 1");assert not cmd("close 3")
        close_write(2)
        assert cmd(f"close {idx}")==["quit"]
        assert own.line()=="timer-remove:23"
        attempted_terminal=True;own.done(d,args);completed=True
        css=(d/"styles.log").read_text().splitlines()
        ncss=4 if ordinary or scene=="expiry-timer" else 8
        c=f'progressbar trough {{ background-color: {theme["background"].strip(chr(34))}; background-image: none; }} '+ \
            f'progressbar trough progress {{ background-color: {theme["accent"].strip(chr(34))}; background-image: none; }}'
        assert css==[c]*ncss,css
        assert own.raw[0].count(b"timer-install:50\n")==own.raw[0].count(b"timer-remove:23\n")==1
        dump(d/"observed-steps.json",step_log)
    finally:
        for i in range(4):close_write(i)
        if not completed and not attempted_terminal:
            own.done(d,args,fail=True)

def run_gui_rounds(out,env,shim_bytes,report,blobs,roles,dotnet,frames,models):
    owned=api["owned_process"]
    abi=out/"abi"
    # Keep all real ABI operations. Its previous layout reader knew only the old
    # summary prefix; admit the one new fixed summary for readback without faking it.
    raw=shim_bytes.decode()
    edits=(
        ('    const char *heading = historical ? review : "Offline synthetic paper\\n";',
         '    const char *shadow = "Synthetic Jev shadow advisory (offline)\\n";\n'
         '    int private_detail = !strncmp(x->summary, shadow, strlen(shadow));\n'
         '    const char *heading = private_detail ? shadow : historical ? review : "Offline synthetic paper\\n";'),
        ('(historical || hourly ? 512u : 140u)', '(private_detail || historical || hourly ? 512u : 140u)'),
        ('    return plot_area(w);', '    abort(); /* Only owned top-level/rows have style in this test. */'),
    )
    for a,z in edits:
        assert raw.count(a)==1;raw=raw.replace(a,z)
    rewritten=raw
    for a,z in reversed(edits):
        assert rewritten.count(z)==1;rewritten=rewritten.replace(z,a)
    assert rewritten.encode()==shim_bytes
    local_abi=abi/"detail-control.c";put(local_abi,raw.encode())
    b,e=owned(["/usr/bin/cc","-std=c11","-Wall","-Wextra","-Werror","-shared","-fPIC",
        "-DSTREAM_ADVISORY","-DEXPLORER_HISTORY","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE",local_abi,"-o",abi/"libgtk-3.so.0"],
        "established-gtk-abi",out,env,18,(65536,65536));assert not b and not e
    b,e=owned(["/usr/bin/nm","-D","--defined-only",abi/"libgtk-3.so.0"],
        "established-abi-export-audit",out,env,8,(65536,65536))
    assert not e
    actual={x.split()[-1] for x in b.decode().splitlines() if x.split()}
    assert {"gtk_widget_get_style_context","gtk_style_context_get_state",
            "gtk_style_context_get_color","gtk_style_context_lookup_color",
            "gtk_css_provider_new","gtk_css_provider_load_from_data",
            "gtk_style_context_add_provider","g_object_unref","g_error_free"} <= actual
    for n in ("libgdk-3.so.0","libglib-2.0.so.0","libgobject-2.0.so.0"):(abi/n).symlink_to("libgtk-3.so.0")
    cases=as_table(blobs["gtk-cases.tsv"]);plans=as_table(blobs["widget-oracle.tsv"])
    assert len(cases)==6 and len(plans)==36 and sum(int(c["maxSteps"]) for c in cases)==72
    start=time.monotonic()
    for row in cases:
        subset=[r for r in plans if r["scenario"]==row["scenario"]]
        assert len(subset)==int(row["maxSteps"]) and [int(r["step"]) for r in subset]==list(range(len(subset)))
        assert time.monotonic()-start<130
        gui(out/"ui"/(row["scenario"]+"-"+row["nativePalette"]),row,subset,blobs,env,abi,roles["opted"],
            roles["gtk-witness"],dotnet,report,frames,models)
    for n,palette in (("ordinary","light"),("opted","dark")):
        assert time.monotonic()-start<130
        gui(out/"ui"/("old-"+n),dict(scenario="old",nativePalette=palette,maxGtkCommands="48"),[],blobs,env,abi,
            roles[n],roles["gtk-witness"],dotnet,report,frames,models,ordinary=True)
    assert time.monotonic()-start<150

def main():
    need(len(sys.argv)==5 and sys.argv[1]=="--dotnet" and sys.argv[3]=="--out" and sys.flags.isolated and
         sys.flags.dont_write_bytecode and not sys.flags.optimize and sys.platform=="linux" and os.uname().machine=="x86_64",
         "Use the explicit isolated Linux x64 no-IP test entry point.")
    api["no_ip"]()
    dotnet,out=map(absolute,sys.argv[2::2])
    assert dotnet.name=="dotnet" and dotnet==dotnet.resolve(strict=True) and os.access(dotnet,os.X_OK)
    assert out.parent==out.parent.resolve(strict=True) and not out.is_relative_to(ROOT) and not out.exists() and not out.is_symlink()
    source=api["source_identity"](); blobs=lit(); api["literal_pins"]()
    read_exact(OLD/"run_offline.py",HEADLESS)
    shim=HERE.parent/"fake_native_reattach_gtk.c";shim_bytes=read_exact(shim,GTK_ABI)
    out.mkdir(mode=0o700)
    for n in ("home","packages","tmp","xdg","abi","ui"): (out/n).mkdir(mode=0o700)
    env={"HOME":str(out/"home"),"DOTNET_CLI_HOME":str(out/"home"),"NUGET_PACKAGES":str(out/"packages"),
         "XDG_RUNTIME_DIR":str(out/"xdg"),"TMPDIR":str(out/"tmp"),"DOTNET_ROOT":str(dotnet.parent),
         "PATH":str(dotnet.parent)+":/usr/bin:/bin","LANG":"C","LC_ALL":"C","TZ":"UTC",
         "DOTNET_NOLOGO":"1","DOTNET_CLI_TELEMETRY_OPTOUT":"1","DOTNET_CLI_USE_MSBUILD_SERVER":"0",
         "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE":"1","DOTNET_MULTILEVEL_LOOKUP":"0"}
    owned=api["owned_process"]
    b,e=owned([dotnet,"--version"],"sdk",out,env,8,(1024,1024));assert not e and b==b"10.0.403\n"
    put(out/"NuGet.Config",b"<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>\n")
    dump(out/"intent.json",dict(source=source,privateLiteral=PIN,noIP=True,focusCases=6))
    same=out/"verified-headless"
    b,e=owned([sys.executable,"-I","-B",OLD/"run_offline.py","--dotnet",dotnet,"--out",same],
        "existing-real-headless",out,env,160,(1<<20,64<<10))
    assert not e
    old=json.loads(b);assert old["cases"]==14 and old["authoredRows"]==108 and old["nativeOwners"]==2 and old["oldRouteSha256"]==LEGACY_STATUS
    formats=as_table(blobs["native-formats.tsv"])
    frames,models=check_owner_output(same,formats)
    f=extra_build(dotnet,out,env,out,"false",ROOT/"src"/CORE/(CORE+".csproj"),["-p:EgmShadowAdvisoryEvidence=false"])
    w=extra_build(dotnet,out,env,out,"gtk-witness",HERE/"OwnedShadowGtkWitness.csproj",[])
    targets={"ordinary":[CORE,"Egm.Snapshot"],"opted":[CORE,"Egm.Snapshot"],"replay":["Egm.Replay","Egm.Snapshot"],
        "witness":["ShadowEvidenceWitness"],"false":[CORE,"Egm.Snapshot"],"gtk-witness":["OwnedShadowGtkWitness"]}
    roles={};graphs={}
    for n,x in targets.items():
        base= same if n in api["RESOURCES"] else out
        folder=base/"artifacts"/api["RESOURCES"][n][0] if base==same else f if n=="false" else w
        roles[n],graphs[n]=inspect_graph(base,folder,n,x,n=="opted")
    all_ids=[(rec["device"],rec["inode"]) for graph in graphs.values() for rec in graph["files"].values()]
    assert len(set(all_ids))==len(all_ids)
    dump(out/"actual-closed-graph.json",graphs)
    shapes={}
    for n in ("ordinary","false","opted"):
        b,e=owned([dotnet,roles["gtk-witness"],roles[n],"shape"],"shape-"+n,out,env,8,(32768,4096))
        assert not e;shapes[n]=json.loads(b)
    assert shapes["ordinary"]==shapes["false"] and shapes["ordinary"]["types"]==[]
    assert shapes["opted"]["types"]==["NativeShadowDetailSession","ShadowAdvisoryMailbox","ShadowBinding","ShadowTicket","ShadowView"]
    assert not any("RunShadowDetail" in x["abi"] for x in shapes["ordinary"]["methods"])
    assert sum("RunShadowDetail" in x["abi"] for x in shapes["opted"]["methods"])==1
    for p in ("NativePresentation.cs","NativeReattachFeed.cs","CurrentStreamAdvisory.cs","Program.cs"):
        assert SYMBOL not in (ROOT/"src"/CORE/p).read_text()
    dump(out/"ordinary-and-opted-types.json",shapes)
    run_gui_rounds(out,env,shim_bytes,same/"evidence"/"generated-rule-report"/"stdout",
                   blobs,roles,dotnet,frames,models)
    assert api["source_identity"]()==source
    summary=dict(source=source,actualPrivateGtkCases=6,authoredPrivateUiRows=72,oldGtkCases=2,oldHeadless=14,
                 oldRows=108,ordinaryFalseILParity=True,authoritativeNativeAndRulesUnchanged=True,
                 currentJeVIsSynthetic=True,providerCalls=0,orderAuthority=False)
    dump(out/"actual-complete.json",summary)
    print(json.dumps(summary,sort_keys=True))
if __name__=="__main__": main()
