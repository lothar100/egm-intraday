"""Opt-in chart state/geometry oracle from real retained native receipts."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PAIR = "be3166094a6ce4935b26f7a5839b8d51b624002ebd57a34dc92646da9cf9f813"
SYMBOLS = "0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def positive(argv, out, env):
    p = subprocess.run(argv,cwd=out,env=env,capture_output=True,timeout=90)
    assert p.returncode == 0 and not p.stderr, (p.returncode,p.stdout,p.stderr)
    return p.stdout


def main():
    view, pair, symbols, out = (Path(p).resolve() for p in sys.argv[1:])
    assert not out.is_relative_to(ROOT)
    os.umask(0o077)
    out.mkdir(mode=0o700)
    raw = pair.read_bytes()
    tracks = symbols.read_bytes()
    assert len(raw)==470889 and sha(raw)==PAIR and len(tracks)==211344 and sha(tracks)==SYMBOLS
    hour,owner = raw.splitlines(keepends=True)
    assert sha(hour)=="0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"
    assert sha(owner)=="4798aae6195cc6ff0074ecbecf9a65eafdbc48a19cba084e79ce0152e7dc3fb2"
    (out/"hour.json").write_bytes(hour)
    (out/"owner.json").write_bytes(owner)
    (out/"symbols.json").write_bytes(tracks)
    home=out/"private home"
    runtime=out/"private runtime"
    home.mkdir(mode=0o700)
    runtime.mkdir(mode=0o700)
    host=Path(shutil.which("dotnet")).resolve(strict=True)
    env=dict(HOME=str(home),DOTNET_CLI_HOME=str(home),XDG_RUNTIME_DIR=str(runtime),DOTNET_NOLOGO="1",
             DOTNET_CLI_TELEMETRY_OPTOUT="1",PATH="/usr/bin:/bin",LANG="C",TZ="UTC")
    (out/"ChartActivityOracle.csproj").write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>')
    (out/"NuGet.Config").write_text("<configuration><packageSources><clear /></packageSources>"
                                  "<auditSources><clear /></auditSources></configuration>")
    shutil.copyfile(ROOT/"tests/paper_hour_chart_activity_oracle.cs",out/"Program.cs")
    log = positive([host,"build","-c","Release","--configfile",out/"NuGet.Config","-p:NuGetAudit=false",
                    "-p:UseSharedCompilation=false","-m:1","-nr:false","--warnaserror"],out,env)
    (out/"oracle-build.log").write_bytes(log)
    proof = positive([host,out/"bin/Release/net10.0/ChartActivityOracle.dll",view,out/"hour.json",out/"owner.json",
                      out/"symbols.json"],out,env)
    (out/"proof.log").write_bytes(proof)
    sys.stdout.buffer.write(proof)


if __name__=="__main__":
    main()
