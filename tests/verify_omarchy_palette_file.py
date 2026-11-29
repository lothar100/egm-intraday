"""Check optional official palette reads, actual GTK parser and per-widget application."""
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from verify_explorer_history import PREVIEW, fake
from verify_joint_manual_review import HEAD, interactive, verify_trace
from verify_joint_paper_operator import products
from verify_current_stream_advisory import EXPECTED, actual_bars
from verify_portable_omarchy_demo import runtime_only
from verify_portable_omarchy_joint import entry

ROOT=Path(__file__).resolve().parents[1]
EVIDENCE,REPORT=(Path(x).resolve() for x in sys.argv[1:])
# Relevant literal values in the three official v4.5.0 theme files (see runbook).
OFFICIAL={
    "tokyo-night":("dark","1a1b26","a9b1d6","7aa2f7","eb927b","ad8ee6"),
    "catppuccin":("dark","1e1e2e","cdd6f4","89b4fa","f6b6ab","f5c2e7"),
    "flexoki-light":("light","FFFCF0","100F0F","205EA6","d0772b","CE5D97"),
}
def rows(spec):
    mode,bg,fg,accent,warn,mark=spec
    return (f'# opaque data-only comment\nmode = "{mode}"\nselection = "#1caf32"\n'
            + "\n".join(f'{k} = "#{v}"' for k,v in zip(
                ["background","foreground","accent","orange","magenta"],[bg,fg,accent,warn,mark],strict=True))
            + '\nunknown = true # harmless\n')
def rgb(token):
    return tuple(int(token[i:i+2],16)/255 for i in (0,2,4))
def rounded(pair): return tuple(round(x,6) for x in pair)
def colors(gui,which):
    line,=gui.call(f"palette {which}")
    _,paints,dots,lines,*c=line.split(":");assert paints=="1"
    return [rounded(tuple(map(float,r.split(",")))) for r in c],int(dots)
def css(spec):
    _,bg,_,color,*_=spec
    return (f"progressbar trough {{ background-color: #{bg.lower()}; background-image: none; }} "
            f"progressbar trough progress {{ background-color: #{color.lower()}; background-image: none; }}")
def actual_gtk(s):
    # A real parser check is not a compositor or an actual displayed bar.
    try: gtk=C.CDLL("libgtk-3.so.0"); gobj=C.CDLL("libgobject-2.0.so.0")
    except OSError:return
    gtk.gtk_css_provider_new.restype=C.c_void_p
    gtk.gtk_css_provider_load_from_data.argtypes=[C.c_void_p,C.c_char_p,C.c_ssize_t,C.POINTER(C.c_void_p)]
    gobj.g_object_unref.argtypes=[C.c_void_p]
    p=gtk.gtk_css_provider_new();e=C.c_void_p();b=s.encode();assert p
    try:assert gtk.gtk_css_provider_load_from_data(p,b,len(b),C.byref(e)) and not e.value
    finally:gobj.g_object_unref(p)
def wait_ready(gui):
    assert [gui.line(time.monotonic()+9) for _ in range(3)]==["backend:wayland","init","ready"]
def stop(proc,gui,detail=2):
    for n in (0,1,3): assert not gui.call(f"close {n}")
    assert gui.call(f"close {detail}")==["quit"] and proc.wait(timeout=6)==0 and not proc.stderr.read()

with TemporaryDirectory(prefix="paper-omarchy-palette-") as tmp:
    d=Path(tmp);proof,*_=products(EVIDENCE,d);dll=EVIDENCE/PREVIEW
    compiler=shutil.which("cc");assert compiler
    env=fake(d/"ABI Cairo",compiler,"-DSTREAM_ADVISORY","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE")
    def home(name):
        h=d/name;dt=h/".local/state/omarchy/current/theme";dt.mkdir(parents=True)
        return h,dt/"colors.toml"

    for name,spec in OFFICIAL.items():
        h,f=home(name);f.write_text(rows(spec));trace=d/(name+"-provider")
        actual_gtk(css(spec))
        pen=rounded(rgb(spec[3]));surface=rounded(rgb(spec[1]));level=spec[0]
        session=dict(env,HOME=str(h),EGM_CAIRO_THEME_CASE=level,EGM_TEST_OMARCHY_PROVIDER_TRACE=str(trace))
        with interactive(dll,proof,session) as (p,gui):
            wait_ready(gui)
            assert trace.read_text().splitlines()==[css(spec)]*4
            assert colors(gui,0)==([surface],0)
            assert not gui.call("activate 1 Next recorded cut")
            chart,n=colors(gui,0);assert chart[:3]==[surface,rounded(rgb(spec[2])),pen] and n==2
            actual_bars(gui,2,EXPECTED[1])
            assert not gui.call("activate 2 Next recorded cut")
            actual_bars(gui,2,EXPECTED[2])
            # One selected sample per GUI launch even if the file is changed before reopen.
            f.write_text(rows(OFFICIAL["catppuccin" if name!="catppuccin" else "tokyo-night"]))
            assert not gui.call("close 2")
            assert not gui.call("activate 0 Detail")
            assert trace.read_text().splitlines()==[css(spec)]*8
            assert colors(gui,0)[0][2]==pen and colors(gui,0)[0][0]==surface
            assert not gui.call("activate 4 Next recorded cut")
            actual_bars(gui,4,EXPECTED[3])
            assert not gui.call("activate 4 Next recorded cut")
            assert colors(gui,0)==([surface],0)
            stop(p,gui,4)
        result=subprocess.run(["dotnet",dll,HEAD,*proof],env=session,capture_output=True,timeout=8)
        assert result.returncode==0 and not result.stderr
        assert hashlib.sha256(result.stdout).hexdigest()=="e68913392a4bf7209975ce38493297d07c7b64a883a0ab6ffbc137ff22696cf1"
        assert trace.read_text().splitlines()==[css(spec)]*8 # No provider or visual side effects after headless.

    normal=rows(OFFICIAL["tokyo-night"])
    faults={"missing":None,"invalid":normal.replace("#7aa2f7","red; evil"),
            "partial":normal.replace('accent = "#7aa2f7"\n',''),
            "duplicate":normal+'accent = "#112233"\n',
            "table":normal+'[unsafe]\nbackground = "#012345"\n',
            "multiline":normal+'unknown = """text\nvalue"""\n',
            "contrast":normal.replace("#7aa2f7","#1a1b26"), "oversize":normal+"#"*9000,
            "wrongGtkMode":normal,"badutf8":normal,"linked":normal,"linkedAncestor":normal,"fifo":normal,"hardlink":normal}
    for name,v in faults.items():
        h,f=home("fallback-"+name);trace=d/(name+"-provider")
        level="light" if name=="wrongGtkMode" else "dark"
        if name=="linked":
            actual=f.with_name("elsewhere");actual.write_text(v);f.symlink_to(actual)
        elif name=="linkedAncestor":
            old=f.parent.with_name("other");f.parent.rename(old);(old/f.name).write_text(v);f.parent.symlink_to(old,target_is_directory=True)
        elif name=="hardlink":
            target=f.with_name("elsewhere");target.write_text(v);os.link(target,f)
        elif name=="fifo":os.mkfifo(f,0o600)
        elif name=="badutf8":f.write_bytes(v.encode()+b"\xff")
        elif v is not None:f.write_text(v)
        with interactive(dll,proof,dict(env,HOME=str(h),EGM_CAIRO_THEME_CASE=level,EGM_TEST_OMARCHY_PROVIDER_TRACE=str(trace))) as (p,gui):
            wait_ready(gui)
            assert colors(gui,0)==([((.93 if level=="light" else .14),)*3],0)
            assert not trace.exists()
            stop(p,gui)

    # The real checkout and source-free portable entry points both reach the
    # shared visible app. This fixture only constructs the existing package
    # shape; the full guard separately checks the ordinary trusted exporter.
    opts=fake(d/"automatic GTK review",compiler,"-DSTREAM_ADVISORY","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE","-DREVIEW_LAUNCHER")
    sys.path.insert(0,str(ROOT/"ops"))
    import omarchy_paced_stream as portable
    slots={name:(EVIDENCE/relative).read_bytes() for name,relative,_,_,_ in portable.BUILD_SLOTS}
    manifest=portable.build_manifest(slots)
    mp=EVIDENCE/"demo-build.sha256"
    if mp.is_file(): assert mp.read_bytes()==manifest
    else: mp.write_bytes(manifest)  # only used in the isolated focused-build projection
    buildpin=hashlib.sha256(manifest).hexdigest()
    merged=[entry(slot,data) for slot,data in slots.items()]
    merged.extend(entry(n,(ROOT/"fixtures"/n).read_bytes()) for n,_,_ in portable.JOINT_FIXTURES)
    package=d/"portable capsule"
    package.write_bytes(portable.canonical_capsule(dict(schemaVersion=1,kind=portable.JOINT_CAPSULE_KIND,
        sourceCommit="1"*40,sourceTree="2"*40,buildManifestSha256=buildpin,members=merged)))
    pin=hashlib.sha256(package.read_bytes()).hexdigest()
    h,f=home("portable-home")
    f.write_text(rows(OFFICIAL["tokyo-night"]))
    helper=d/"trusted standalone helper.py";shutil.copyfile(ROOT/"ops/omarchy_paced_stream.py",helper)
    runtime=runtime_only(d)
    for name,argv in [
        ("checkout",[sys.executable,"-B",ROOT/"ops/omarchy_joint_paper.py",EVIDENCE,buildpin,"--review","--gtk"]),
        ("portable",[sys.executable,"-I",helper,"open-joint",package,pin,buildpin,"--review","--gtk"]),
    ]:
        proof_trace=d/(name+"-trace");provider_trace=d/(name+"-style")
        runenv=dict(opts,HOME=str(h),EGM_CAIRO_THEME_CASE="dark",EGM_TEST_OMARCHY_PROVIDER_TRACE=str(provider_trace),
                    EGM_JOINT_REVIEW_ABI_TRACE=str(proof_trace))
        if name=="portable":runenv["PATH"]=str(runtime.parent)
        result=subprocess.run(argv,env=runenv,cwd=d,capture_output=True,timeout=15)
        assert result.returncode==0 and not result.stderr and not result.stdout,result
        verify_trace(proof_trace)
        assert provider_trace.read_text().splitlines()==[css(OFFICIAL["tokyo-night"])]*8

REPORT.write_text('{"syntheticOnly":true,"officialPalettes":3,"applicationWidgetOnly":true,"relaunchUsesCurrentPalette":true,"noGlobalThemeMutation":true,"displayedBarPixelsVerified":false,"checkoutAndPortableGtk":true,"headlessUnchanged":true}\n')
print("PASS: sampled official literal Omarchy colors, guarded fallback, scoped GTK provider/real parser and unchanged headless.")
