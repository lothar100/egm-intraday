"""Prove the offline entry refuses bad runtime layouts before any work or evidence."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
RUN=ROOT/"tests/run_offline.sh"
BASH=shutil.which("bash")
FXR=Path("host/fxr")
APP=Path("shared/Microsoft.NETCore.App")
BAD="Offline .NET preflight refused"
assert BASH


def setup(fixture,marker):
    root=fixture/"selected .NET root";root.mkdir(mode=0o700,parents=True)
    host=root/"dotnet"
    host.write_text(f"#!/bin/sh\nprintf called > {shlex.quote(str(marker))}\nexit 77\n")
    host.chmod(0o700)
    for role in (FXR,APP):
        p=root/role/"10.0.9";p.mkdir(parents=True,mode=0o700)
        (p/"opaque runtime payload").write_bytes(b"synthetic layout test")
    return root


def execute(env,*flags,cwd=ROOT):
    p=subprocess.run([BASH,str(RUN),*map(str,flags)],env=env,cwd=cwd,timeout=10,capture_output=True,text=True)
    assert "Writing evidence" not in p.stdout and "Determining projects" not in p.stdout,p
    return p


with tempfile.TemporaryDirectory(prefix="egm-runtime-preflight-") as temp:
    d=Path(temp); location=d/"space in explicit parent";location.mkdir()
    temp_default=d/"private temp";temp_default.mkdir()
    for name in ("shim","fxr-root","app-root","fxr-version","app-version","fxr-payload","app-payload","mixed"):
        case=d/name;marker=case/"host-actually-called"
        root=setup(case,marker)
        env=dict(os.environ,PATH=str(root)+":"+os.environ["PATH"],TMPDIR=str(temp_default))
        if name=="shim":
            shutil.rmtree(root/"host")
        elif name=="mixed":
            alternate=root/APP/"11.0.0";alternate.mkdir();(alternate/"payload").write_text("other runtime")
        else:
            role=FXR if name.startswith("fxr") else APP
            rel=role if name.endswith("root") else role/"10.0.9" if name.endswith("version") else role/"10.0.9"/"opaque runtime payload"
            target=root/rel
            moved=case/"separately materialized .NET path"
            target.rename(moved);target.symlink_to(moved)
        existing=location/f"{name}-untouched";existing.write_bytes(b"sentinel")
        prospective=location/f"{name} prospective"
        p=execute(env,prospective)
        assert p.returncode==2 and not p.stdout and BAD in p.stderr and str(root/"dotnet") in p.stderr,p
        assert "exactly one 10.x host/fxr" in p.stderr and "PATH=" in p.stderr and "No build or evidence directory" in p.stderr,p
        assert not prospective.exists() and not marker.exists() and list(temp_default.iterdir())==[]
        # The documented default does not allocate even a temporary evidence root.
        p=execute(env)
        assert p.returncode==2 and not p.stdout and BAD in p.stderr and not marker.exists() and not list(temp_default.iterdir()),p
        p=execute(env,existing)
        assert p.returncode==1 and "Evidence destination already exists" in p.stderr and BAD not in p.stderr,p
        assert existing.read_bytes()==b"sentinel" and not marker.exists()

    p=execute(env,"--help")
    assert p.returncode==0 and p.stdout.startswith("Usage:") and not p.stderr and not marker.exists()
    p=execute(env,location,location)
    assert p.returncode==2 and p.stdout.startswith("Usage:") and not p.stderr and not marker.exists()
    symlink=location/"dangling destination";symlink.symlink_to(location/"not-created")
    p=execute(env,symlink)
    assert p.returncode==1 and "Evidence destination already exists" in p.stderr and symlink.is_symlink(),p
    p=execute(env,ROOT/"nonexistent output inside checkout")
    assert p.returncode==2 and "Evidence must be outside" in p.stderr and not marker.exists(),p
    p=execute(env,location/"missing parent"/"new evidence")
    assert p.returncode!=0 and not (location/"missing parent").exists() and BAD not in p.stderr,p
    # Relative user destinations are resolved in the caller's CWD, while
    # runtime selection and SDK resolution use the actual checkout CWD.
    p=execute(env,"relative report",cwd=location)
    assert p.returncode==2 and BAD in p.stderr and not (location/"relative report").exists(),p
print("PASS: offline runtime preflight refuses shim, symlinked role/version/payload and mixed runtimes before SDK or evidence; help and no-clobber preserved.")
