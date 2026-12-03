"""Compare the actual Hour View projection with untouched main and native synthetic quotes."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from collections import Counter
from decimal import Decimal


ROOT = Path(__file__).resolve().parents[2]
HOUR = "0f8d06a5bfc265b6ed94bb31b4b090bb920b154418011406018f0be87f0be7c0"
TRACKS = "0fee5574cadc7be8ad3d64e7c0d6b35c531332fd9bcefbfd3fb58c1cc14b006f"
EXTRA = [
    ("crypto:eth-usd", "Complete", 720),
    ("stock:aapl", "Playing", 0),
    ("paper:test", "Paused", 3),
    ("stock:aapl", "Paused", 3),
    ("paper:test", "Paused", 3),
    ("paper:test", "Playing", 3),
    ("paper:test", "Playing", 4),
]


def require(condition, context):
    if not condition:
        raise AssertionError(context)


def focus(argv, out, env, *, build_log=None):
    result = subprocess.run(argv, cwd=out, env=env, capture_output=True, timeout=90)
    diagnostic = result.stderr.strip()
    if build_log is not None:
        (out / build_log).write_bytes(result.stdout)
        (out / (build_log + ".stderr")).write_bytes(result.stderr)
    # The isolated Windows CLI can report this before starting a successful
    # build, despite the SDK workload resolver being disabled. Preserve it.
    optional_workload_notice = (os.name == "nt" and build_log is not None and diagnostic ==
                                b'An issue was encountered verifying workloads. For more information, run "dotnet workload update".')
    require(result.returncode == 0 and (not result.stderr or optional_workload_notice),
            (result.returncode, result.stdout[-800:], result.stderr))
    return result.stdout


def native_receipt(dotnet, dll, tag, pin, out, env):
    data = focus([dotnet, dll, "capture-synthetic-" + tag], out, env)
    require(hashlib.sha256(data).hexdigest() == pin, "changed exact native " + tag)
    path = out / (tag + ".json")
    path.write_bytes(data)
    return path, json.loads(data, parse_float=Decimal)


def expected(current, previous):
    if current["bid"] is None:
        return "unavailable", "unavailable"
    spread = Decimal(current["ask"]) - Decimal(current["bid"])
    if previous is None or previous["bid"] is None:
        return f"{spread:.2f}", "unavailable"
    change = Decimal(current["bid"]) - Decimal(previous["bid"])
    return f"{spread:.2f}", f"{change:+.2f}" if change else "0.00"


def main():
    require(len(sys.argv) == 5, "expected native DLL, baseline DLL, candidate DLL, and new evidence directory")
    native, baseline, candidate = [Path(p).resolve(strict=True) for p in sys.argv[1:4]]
    out = Path(sys.argv[4]).resolve()
    require(not out.is_relative_to(ROOT), "use a new external evidence directory")
    dotnet = Path(shutil.which("dotnet")).resolve(strict=True)
    os.umask(0o077)
    out.mkdir(mode=0o700)
    home, scratch = out / "home", out / "temp"
    home.mkdir(mode=0o700)
    scratch.mkdir(mode=0o700)
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    if os.name == "nt":
        for key in ("APPDATA", "LOCALAPPDATA"):
            local = home / key
            local.mkdir(mode=0o700)
            env[key] = str(local)
        env["USERPROFILE"] = str(home)
        env["PROGRAMDATA"] = str(home)
        # NuGet 7 needs one of these even with an explicit empty config.
        env.update(ProgramFiles=str(home), ProgramW6432=str(home))
        env["ProgramFiles(x86)"] = str(home)
    env.update(DOTNET_CLI_HOME=str(home), NUGET_PACKAGES=str(out / "packages"),
               DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1", HOME=str(home),
               TMP=str(scratch), TEMP=str(scratch), TMPDIR=str(scratch),
               PATH=str(dotnet.parent), MSBuildEnableWorkloadResolver="false",
               DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE="true")
    shutil.copyfile(ROOT / "global.json", out / "global.json")
    hour_path, hour = native_receipt(dotnet, native, "paper-hour", HOUR, out, env)
    explorer_path, explorer = native_receipt(dotnet, native, "symbol-explorer", TRACKS, out, env)

    project = out / "ReadoutWitness.csproj"
    project.write_text(
        '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><OutputType>Exe</OutputType>'
        '<TargetFramework>net10.0</TargetFramework><ImplicitUsings>enable</ImplicitUsings>'
        '<Nullable>enable</Nullable></PropertyGroup></Project>', encoding="utf-8")
    config = out / "ClearFeeds.config"
    config.write_text("<configuration><packageSources><clear /></packageSources>"
                      "<auditSources><clear /></auditSources></configuration>", encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("Runner.cs"), out / "Program.cs")
    focus([dotnet, "build", project, "-c", "Release", "--configfile", config, "--warnaserror",
                   "--disable-build-servers", "-p:UseSharedCompilation=false", "-p:NuGetAudit=false",
           "-m:1"], out, env, build_log="witness-build.log")
    dll = out / "bin/Release/net10.0/ReadoutWitness.dll"
    raw = focus([dotnet, dll, baseline, candidate, hour_path, explorer_path], out, env)
    (out / "projection-check.json").write_bytes(raw)

    graph = {"no-explorer": hour["cuts"], "paper:test": hour["cuts"],
             **{track["key"]: track["cuts"] for track in explorer["tracks"]}}
    wanted = [(key, "Complete" if n == 720 else "Playing", n) for n in range(721) for key in graph]
    doc = json.loads(raw)
    require(doc["admission"] in ("production-capture", "test-only-pinned-hydration"), "witness admission")
    require([(c["Key"], c["State"], c["Cut"]) for c in doc["rows"]] == wanted + EXTRA, "full projection roster")
    counts = Counter()
    readouts = {}
    for row in doc["rows"]:
        key, cut = row["Key"], row["Cut"]
        quotes = graph[key]
        spread, change = expected(quotes[cut], quotes[cut - 1] if cut else None)
        label = f"Recorded spread: {spread} | Bid change vs. 5 s ago: {change}"
        require(row["Readout"] == label, (key, cut, label, row["Readout"]))
        category = ("unavailable" if spread == "unavailable" else "no previous" if change == "unavailable" else
                    "zero" if change == "0.00" else "up" if change.startswith("+") else "down")
        counts[category] += 1
        if row["State"] == "Playing":
            readouts[(key, cut)] = (spread, change)
    require(set(counts) == {"unavailable", "no previous", "zero", "up", "down"}, counts)
    for key, cut, spread, change in [
        ("paper:test", 3, "0.02", "0.00"),
        ("paper:test", 175, "unavailable", "unavailable"),
        ("paper:test", 499, "0.11", "unavailable"),
        ("stock:aapl", 178, "unavailable", "unavailable"),
        ("stock:aapl", 253, "0.16", "unavailable"),
    ]:
        require(readouts[key, cut] == (spread, change), (key, cut, readouts[key, cut]))
    result = {"projections": len(doc["rows"]), "admission": doc["admission"], "outcomes": dict(counts),
              "unchanged": "entire baseline plan apart from the added Chart row; all plots, Detail text and fill recency"}
    proof = json.dumps(result, sort_keys=True)
    (out / "proof.json").write_text(proof + "\n", encoding="utf-8")
    print(proof)


if __name__ == "__main__":
    main()
