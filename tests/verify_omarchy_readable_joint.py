"""Same-cut decision text and effective GTK palette through real Cairo callsites."""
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
from verify_joint_manual_review import HEAD, interactive
from verify_joint_paper_operator import products
from verify_current_stream_advisory import EXPECTED, actual_bars

BASE=Path(__file__).resolve().parents[1]
EVIDENCE,REPORT=(Path(x).resolve() for x in sys.argv[1:])

def lum(rgb):
    def f(x):return x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4
    return sum(r*f(c) for r,c in zip((.2126,.7152,.0722),rgb))
def contrast(a,b):
    p,q=sorted([lum(a),lum(b)])
    return (q+.05)/(p+.05)

def palette(gui,which):
    raw,=gui.call(f"palette {which}")
    label,paints,dots,lines,*colors=raw.split(":")
    assert label=="palette" and paints=="1",raw
    return ([tuple(map(float,c.split(","))) for c in colors],int(dots),int(lines))

def text(gui,which=2):
    found=[r for r in gui.call("layout") if r.startswith(f"viewport:{which}:")]
    assert len(found)==1
    return bytes.fromhex(found[0].split(":")[4]).decode()

def ordered(body,first,why,forecast="Separate authored forecast (not live Jev)"):
    assert body.index("What happened?")<body.index("Why?")<body.index(forecast)
    assert first in body and why in body,body

def rgb8(color):
    return bytes(round(channel * 255) for channel in color)


def check_theme_pens(work, dll, proof, env, reference):
    # Mode, observed GTK mode, bg, fg, accent, optional orange, expected rendered ask.
    cases = [
        ("dark", "dark", "121212", "ffffff", "ffb063", None, "7db8ff"),
        ("light", "light", "fafafa", "000000", "ba4012", None, "1247ad"),
        ("dark", "dark", "121212", "ffffff", "ffb063", "121212", "7db8ff"),
        ("dark", "dark", "121212", "ffffff", "ffb063", "ffb063", "ffb063"),
        ("light", "light", "fafafa", "000000", "ba4012", "123456", "123456"),
        # The usual ask clears 3:1 before rounding but misses it at RGB8.
        ("light", "light", "ccbf9a", "000000", "1247ad", None, "000000"),
        ("light", "light", "777777", "000000", "000000", None, "1a1f26"),
        ("dark", "light", "121212", "ffffff", "ffb063", None, "8c400a"),
    ]
    for i, (mode, observed, bg, fg, accent, orange, ask) in enumerate(cases):
        home = work / f"home-{i}"
        theme = home / ".local/state/omarchy/current/theme"
        theme.mkdir(parents=True)
        values = dict(mode=mode, background="#" + bg, foreground="#" + fg, accent="#" + accent)
        if orange is not None:
            values["orange"] = "#" + orange
        (theme / "colors.toml").write_text("".join(f'{k} = "{v}"\n' for k, v in values.items()))
        trace = home / "provider.log"
        session = dict(env, HOME=str(home), EGM_CAIRO_THEME_CASE=observed,
                       EGM_TEST_OMARCHY_PROVIDER_TRACE=str(trace))
        css = (f"progressbar trough {{ background-color: #{bg}; background-image: none; }} "
               f"progressbar trough progress {{ background-color: #{accent}; background-image: none; }}")
        surface, bid = (bg, accent) if mode == observed else ("ededed", "0d5e96")

        def check_paint(gui, revision):
            colors, dots, lines = palette(gui, 0)
            assert (dots, lines) == (2 * revision, 2 * revision)
            paint = [rgb8(c) for c in colors]
            assert [p.hex() for p in (paint[0], *paint[2:])] == [surface, bid, ask]
            bg8, axis8, bid8, ask8 = [tuple(v / 255 for v in p) for p in paint]
            assert contrast(bg8, axis8) >= 4.5
            assert min(contrast(bg8, bid8), contrast(bg8, ask8)) >= 3

        with interactive(dll, proof, session) as (proc, gui):
            assert [gui.line(time.monotonic()+8) for _ in range(3)] == ["backend:wayland", "init", "ready"]
            for revision in (1, 2):
                assert not gui.call("activate 1 Next recorded cut")
                check_paint(gui, revision)
                assert text(gui) == reference[revision]
                actual_bars(gui, 2, EXPECTED[revision])
            assert not gui.call("close 2") and not gui.call("activate 0 Detail")
            assert text(gui, 4) == reference[2]
            actual_bars(gui, 4, EXPECTED[2])
            check_paint(gui, 2)
            if mode == observed:
                assert trace.read_text().splitlines() == [css] * 8
            else:
                assert not trace.exists()
            for window in (0, 1, 3):
                assert not gui.call(f"close {window}")
            assert gui.call("close 4") == ["quit"] and proc.wait(timeout=8) == 0 and not proc.stderr.read()


with TemporaryDirectory(prefix="egm-readable-joint-") as tmp:
    d=Path(tmp); proof,frames,tape,clock=products(EVIDENCE,d);dll=EVIDENCE/PREVIEW
    head=subprocess.run(["dotnet",dll,HEAD,*proof],capture_output=True,timeout=8)
    assert head.returncode==0 and not head.stderr,(head.args,head.returncode,head.stderr,head.stdout[:200])
    assert hashlib.sha256(head.stdout).hexdigest()=="e68913392a4bf7209975ce38493297d07c7b64a883a0ab6ffbc137ff22696cf1",hashlib.sha256(head.stdout).hexdigest()
    compiler=shutil.which("cc");assert compiler
    linker=fake(d/"gtk with theme",compiler,"-DSTREAM_ADVISORY","-DTHEME_PROBE")
    linker["HOME"]=str(d)  # Exercise the GTK-only path independently of the caller's theme file.
    reference={}
    expected={"light":(.93,)*3,"dark":(.14,)*3,"missing":(.10,.12,.15),
              "malformed":(.98,)*3,"low":(.93,)*3}
    for mode,bg in expected.items():
        with interactive(dll,proof,dict(linker,EGM_CAIRO_THEME_CASE=mode)) as (proc,gui):
            assert [gui.line(time.monotonic()+8) for _ in range(3)]==["backend:wayland","init","ready"]
            assert palette(gui,0)==([bg],0,0)
            ordered(text(gui),"No paper decision yet","start of the recorded replay")
            assert not gui.call("activate 1 Next recorded cut")
            ordered(text(gui),"simulated buy was blocked","4-unit limit (0% Block)")
            reference.setdefault(1, text(gui))
            actual_bars(gui,2,EXPECTED[1])
            colors,dots,lines=palette(gui,0)
            assert len(colors)==4 and colors[0]==bg and dots==2 and lines>0
            assert contrast(bg,colors[1])>=4.5 and all(contrast(bg,c)>=3 for c in colors[2:])
            if mode=="light": assert colors[2:]==[(.05,.37,.59),(.55,.25,.04)]
            if mode=="dark": assert colors[2:]==[(.30,.72,1),(1,.70,.30)]
            if mode=="low": assert colors[2]!=(.93,.93,.93)
            assert not gui.call("size 0 8 8")
            assert palette(gui,0)==([bg],0,0)
            assert not gui.call("size 0 300 180")
            assert not gui.call("activate 2 Next recorded cut")
            reserve=text(gui)
            reference.setdefault(2, reserve)
            ordered(reserve,"reserved 4 units for a buy. Nothing filled.","4-unit limit (100% Pass). Held units: 0.")
            assert "received too late and withheld" in reserve
            actual_bars(gui,2,EXPECTED[2])
            assert not gui.call("close 2")
            assert not gui.call("activate 0 Detail") and text(gui,4)==reserve
            assert not gui.call("activate 4 Next recorded cut")
            ordered(text(gui,4),"No new order was placed","not evaluated, so there is no percentage")
            actual_bars(gui,4,EXPECTED[3])
            assert not gui.call("activate 4 Next recorded cut")
            ordered(text(gui,4),"recorded replay ended","not a new order, fill or cancellation")
            assert palette(gui,0)==([bg],0,0)
            for i in (0,1,3): assert not gui.call(f"close {i}")
            assert gui.call("close 4")==["quit"] and proc.wait(timeout=8)==0 and not proc.stderr.read()
    staged = fake(d/"gtk with staged palette",compiler,"-DSTREAM_ADVISORY","-DTHEME_PROBE","-DOMARCHY_FILE_PROBE")
    check_theme_pens(d, dll, proof, staged, reference)
REPORT.write_text('{"syntheticOnly":true,"sameHistoricalCuts":5,"nativePaletteCases":5,"stagedPenCases":8,"headlessUnchanged":true,"forcedTheme":false,"realDesktopTestByGuard":false}\n')
print("PASS: plain recorded decisions above advisory, unchanged headless, underlying Cairo theme paint and clear including contrast fallbacks.")
