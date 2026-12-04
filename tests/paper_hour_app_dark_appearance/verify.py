"""Windows-only CLI and managed acceptance. Never initializes GTK or opens a display."""
from collections import Counter
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src/Egm.Omarchy.Preview"
PAIR = runpy.run_path(str(ROOT / "tests/paper_hour_strategy_results/verify.py"))
ADVISORY = runpy.run_path(str(ROOT / "tests/paper_hour_authored_advisory/verify.py"))
need, sha, paused = (PAIR[k] for k in ("need", "sha", "paused_stream"))
GTK, NATIVE, KEYS = (ADVISORY[k] for k in ("GTK", "NATIVE", "KEYS"))
DARK = [GTK, "--appearance", "dark"]
REFUSAL = b"Recorded TEST authored advisory refused: expected the exact four fixture receipts through EOF."
WINDOWS = b"Native GTK needs a local Linux Wayland display; no GTK initialization was attempted."


def trace_sources():
    cli=(SRC/"PaperHourExplorerStrategyResults.cs").read_text(encoding="utf-8")
    gui=(SRC/"GtkDesktop.cs").read_text(encoding="utf-8")
    bridge=(SRC/"GtkDarkAppearance.cs").read_text(encoding="utf-8")
    need('bool dark=args is [GtkAuthoredAdvisory, "--appearance", "dark"]' in cli
         and cli.index("return 2;") < cli.index("Console.OpenStandardInput()")
         < cli.index("CaptureAuthoredAdvisory(input)") < cli.index("GtkDesktop.RunPaperHour(hour,symbols,dark)"),
         "CLI shape before exact receipts before GTK")
    start = gui[gui.index("    private static int Run(NativeWindow[] specs"):gui.index("        try\n        {\n            if (strategies")]
    for first,second in (("if (!HasDisplayEnvironment())","bool ExportsAvailable()"),
                         ('gdk_set_allowed_backends("wayland")',"gtk_init_check(0, 0)"),
                         ("GtkDarkAppearance.Prepare(dark","if (failure is not null)"),
                         ("if (failure is not null)","OmarchyPalette.Sample()"),
                         ("OmarchyPalette.Sample()","foreach (var spec in specs) Open(spec.Role)")):
        need(start.index(first)<start.index(second),("startup source order",first,second))
    need("includeDarkAppearance: dark" in start and 
         "includeDarkAppearance ? GtkDarkAppearance.GtkExports : []" in gui and
         "includeDarkAppearance ? GtkDarkAppearance.ObjectExports : []" in gui,"conditional entire ABI preflight")
    gate=gui[gui.index("            if (!paletteChecked)"):gui.index("            nint label = spec.Scrollable")]
    for item in ("if (dark)", "GtkQuotePalette.EffectiveDark(window)", "UseStagedColors(omarchyTheme, observedDark)",
                 "StyleStatus(observedDark)", "else if (omarchyTheme is { } requested",
                 "GtkQuotePalette.EffectiveDark(window) is bool knownDark && requested.Dark != knownDark"):
        need(item in gate,("actual style gate and preserved default",item))
    imports=set(re.findall(r"private static extern \w+ (\w+)\(",bridge))
    exports=set(re.findall(r'"((?:gtk_|g_)[a-z_]+)"',bridge))
    need(imports==exports and len(imports)==8 and
         not any(word in bridge for word in ("g_object_set(", "g_object_get(", "g_object_unref(", "GTK_THEME",
                                             "File.Write", "Environment.SetEnvironmentVariable", "Process.Start")),
         "every added fixed P/Invoke export, no borrowed pointer release, environment or filesystem modifications")
    return sorted(imports)


def main():
    need(os.name=="nt","Windows-only guard")
    need(len(sys.argv)==6,"NATIVE_DLL BASELINE_PREVIEW_DLL CANDIDATE_PREVIEW_DLL FOURTH_LINE NEW_OUTPUT_DIR")
    native,base,candidate,fourth=(Path(s).resolve(strict=True) for s in sys.argv[1:5])
    out=Path(sys.argv[5]).resolve()
    need(not out.is_relative_to(ROOT),"dedicated output outside source")
    out.mkdir()
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(
        ("DOTNET_","COREHOST_","CORECLR_","COMPLUS_","COR_","NUGET_","WAYLAND_","XDG_RUNTIME_DIR"))}
    dotnet=Path(shutil.which("dotnet")).resolve(strict=True)
    runtime=out/"unsupported runtime"
    runtime.mkdir()
    env.update(DOTNET_CLI_HOME=str(out/"home"),NUGET_PACKAGES=str(out/"packages"),
               DOTNET_CLI_TELEMETRY_OPTOUT="1",DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true",
               DOTNET_EnableDiagnostics="0",MSBuildEnableWorkloadResolver="false",DOTNET_NOLOGO="1",
               WAYLAND_DISPLAY="wayland-1",XDG_RUNTIME_DIR=str(runtime))
    def child(args,data=b"",timeout=60):
        return subprocess.run([dotnet,*args],input=data,capture_output=True,cwd=out,env=env,timeout=timeout)
    def good(p,label):
        need(p.returncode==0 and not p.stderr,(label,p.returncode,p.stderr[:400]))
        return p.stdout
    def result(p):
        return (p.returncode,p.stdout,p.stderr.rstrip(b"\r\n"))
    def save(name,data):
        (out/name).write_bytes(data)
    def command(dll,args,data):
        return result(child([dll,*args],data))

    args1=[native,"capture-synthetic-paper-hour-owners"]
    args2=[native,"capture-synthetic-symbol-explorer"]
    pair=good(child(args1),"native same-run owner receipts")
    third=good(child(args2),"native chart witness")
    need(pair==good(child(args1),"native same-run repetition") and
         third==good(child(args2),"native chart repetition"),"byte-identical receipt reproduction")
    fourth=fourth.read_bytes()
    hour,owners=pair.splitlines(keepends=True)
    triple=pair+third
    whole=triple+fourth
    need(len(whole)==691357 and sha(whole)==ADVISORY["JOINED"] and sha(fourth)==ADVISORY["PIN"],
         "pre-reviewed four physical LF records and pins")
    for name,b in zip(("hour.json","owners.json","explorer.json","fourth.jsonl"),(hour,owners,third,fourth),strict=True):
        save(name,b)

    expected=(3,b"",WINDOWS)
    windows_cases=[]
    for dll,args in ((base,[GTK]),(candidate,[GTK]),(candidate,DARK)):
        need(command(dll,args,whole)==expected,"normal Windows exact refusal before GTK")
        code,std,err=paused([dotnet,dll,*args],whole,env,out)
        need((code,std,err.rstrip(b"\r\n"))==expected,"fragmented input stays silent until physical EOF")
        windows_cases.append([dll==candidate,args,code,err.decode().strip()])
    need(not list(runtime.iterdir()),"no Wayland runtime files written")
    malformed=dict(empty=b"",three=triple,truncated=whole[:-1],append_bytes=whole+b"x", append_lf=whole+b"\n",
                   append_record=whole+b"{}\n", swap=pair+fourth+third,
                   substitute=triple+fourth.replace(b'"tradingAuthority":false',b'"tradingAuthority":true',1),
                   too_large=b"x"*(1696*1024+1))
    for name,data in malformed.items():
        need(data!=whole and command(candidate,DARK,data)==(1,b"",REFUSAL),("receipts refused before display",name))
    bad_suffix=[["--appearance"],["dark"],["--appearance","light"],["--appearance","auto"],
                ["--appearance","Dark"],["--Appearance","dark"],["dark","--appearance"],
                ["--appearance=dark"],["--appearance","dark","extra"],["--appearance","dark","--appearance","dark"]]
    for tail in bad_suffix:
        need(command(candidate,[GTK,*tail],whole)==(2,b"",b""),("exact option syntax",tail))
    old_modes=[
        ["--native-paper-hour-authored-advisory-summary",KEYS[0],"--appearance","dark"],
        [NATIVE,KEYS[0],"--appearance","dark"],
        ["--gtk-paper-hour-explorer-strategy-results","--appearance","dark"],
        ["--native-paper-hour-explorer-strategy-results-summary",KEYS[0],"--appearance","dark"],
        ["--gtk-paper-hour-strategy-results","--appearance","dark"],
        ["--gtk-paper-hour","legacy-file.json","--appearance","dark"],
        ["--gtk-paper-hour-explorer","hour.json","chart.json","prefs","--appearance","dark"],
        ["--gtk-probe","--appearance","dark"]
    ]
    for args in old_modes:
        original=command(base,args,whole)
        need(original[0]==2 and not original[1] and command(candidate,args,whole)==original,
             ("other command never accepts active tokens",args))
    output={}
    for key in KEYS:
        data=good(child([candidate,NATIVE,key],whole),"actual ordinary Windows authored views")
        need(data==good(child([base,NATIVE,key],whole),"pinned main view stdout") and data.count(b"\n")==721,
             ("byte-identical entire production JSONL per symbol",key))
        save("actual-"+key.replace(":","-")+".jsonl",data)
        output[key]=dict(rows=721,bytes=len(data),sha256=sha(data))

    export_names=trace_sources()
    shutil.copyfile(ROOT/"global.json",out/"global.json")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"),out/"Program.cs")
    # Compile the exact bridge source with a type-name stand-in only for its
    # never-invoked palette signature. The runtime palette tests use the actual DLL.
    save("PaletteStub.cs",b"namespace Egm.Omarchy.Preview; internal sealed class OmarchyPalette { internal bool Dark => false; }\n")
    save("DarkWitness.csproj",b'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
         b'<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings><Nullable>enable</Nullable>'
         b'</PropertyGroup></Project>')
    shutil.copyfile(SRC/"GtkDarkAppearance.cs",out/"ProductionBridge.cs")
    save("NuGet.Config",b"<configuration><packageSources><clear /></packageSources><auditSources><clear /></auditSources></configuration>")
    b=child(["build","DarkWitness.csproj","-c","Release","--configfile","NuGet.Config","--warnaserror",
             "--disable-build-servers","-p:UseSharedCompilation=false","-p:NuGetAudit=false","-m:1"],timeout=90)
    save("witness-build.out",b.stdout)
    save("witness-build.err",b.stderr)
    if b.stderr.strip()==b"An issue was encountered verifying workloads. For more information, run \x60dotnet workload update\x60.":
        b.stderr=b""
    good(b,"warnings-as-errors witness build")
    managed=good(child([out/"bin/Release/net10.0/DarkWitness.dll",candidate]),"production startup plus linked bridge fake")
    case=json.loads(managed)
    need(len(case["traces"])==19 and len(case["paletteCases"])==9 and
         Counter(row["reused"] for row in case["paletteCases"])=={False:8,True:1} and not case["nativeGtkInvoked"],
         "managed lifecycle and actual production palette controls")
    save("managed.json",managed)
    receipt=dict(base=sha(base.read_bytes()),candidate=sha(candidate.read_bytes()),rows=3605,outputs=output,
                 fixtures=dict(bytes=len(whole),sha256=sha(whole),lineSha256=list(map(sha,(hour,owners,third,fourth)))),
                 windowsCases=windows_cases,malformed=list(malformed),badCli=bad_suffix,unchangedOtherCli=old_modes,
                 fixedExports=export_names,managed=case,actualGtk=False,actualVisual=False)
    proof=(json.dumps(receipt,sort_keys=True,indent=2)+"\n").encode("ascii")
    save("proof.json",proof)
    sys.stdout.buffer.write(proof)


if __name__=="__main__":
    main()

