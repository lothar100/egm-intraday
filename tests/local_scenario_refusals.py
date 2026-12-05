"""Negative controls for the local-only scenario pair format."""
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import local_scenario_split as lab

pair = lab.pair


def refused(name, operation):
    try:
        operation()
    except ValueError:
        print("refused", name)
        return
    raise RuntimeError("unexpected acceptance: " + name)


def main(graph, evidence_pin):
    source = pair.context(lab.COMMIT, lab.TREE, "a" * 64)
    runtime, build = lab.capture(graph, evidence_pin, source)
    rp = pair.digest(runtime)
    packet = lab.scenario(source, "joint", rp)
    sp = pair.digest(packet)

    def check(data, *, pin=None, profile="joint", context=source, runtime_pin=rp, build_pin=build):
        return pair.open_pair(runtime, data, runtime_pin, pin or pair.digest(data),
                              build_pin, context, profile)

    bins, fixtures = check(packet)
    if bins["preview-snapshot"] is not bins["replay-snapshot"]:
        raise RuntimeError("Snapshot storage duplicated")
    other = pair.context(lab.COMMIT, lab.TREE, "b" * 64)
    refused("stale run", lambda: check(lab.scenario(other, "joint", rp)))
    refused("swapped profile", lambda: check(packet, profile="suite"))
    refused("runtime pin", lambda: check(packet, runtime_pin="0" * 64))
    refused("build pin", lambda: check(packet, build_pin="0" * 64))
    refused("scenario pin", lambda: check(packet, pin="0" * 64))
    refused("old pass marker", lambda: check(b"PASS: 145 synthetic suites"))
    refused("trailing", lambda: check(packet + b"x"))
    refused("truncated", lambda: check(packet[:-1]))
    refused("changed member", lambda: check(packet[:-1] + bytes([packet[-1] ^ 1])))
    refused("encoded pair overflow", lambda: check(b"x" * (pair.CAPSULE_LIMIT - len(runtime) + 1)))
    bind = [source, "joint", rp]
    entries = list(fixtures.items())
    refused("extra member", lambda: check(pair.encode(bind, entries + entries[:1])))
    refused("reordered", lambda: check(pair.encode(bind, entries[::-1])))
    name, first = entries[0]
    refused("inflated fixture", lambda: check(pair.encode(bind, [(name, first + b"x"), *entries[1:]])))
    # Local decoder fixture only. These synthetic assembly bytes are never staged or run.
    scenario_size = sum(map(len, fixtures.values()))
    parts = [(row[0], bins[row[0]]) for row in pair.PHYSICAL]
    padding = pair.DECODED_LIMIT - scenario_size - sum(len(raw) for _, raw in parts)
    for extra in (0, 1):
        members = dict(parts)
        members["preview-assembly"] += bytes(padding + extra)
        logical = dict(members, **{"preview-snapshot": members["replay-snapshot"]})
        manifest = pair.digest(lab.reference.build_manifest(logical))
        image = pair.encode([source, "runtime", manifest], members.items())
        image_pin = pair.digest(image)
        data = lab.scenario(source, "joint", image_pin)
        if len(image) + len(data) >= pair.CAPSULE_LIMIT:
            raise RuntimeError("encoded fixture exhausted its budget")
        # Check this exact scenario independently with the full standalone budget.
        pair.decode(data, pair.digest(data), [source, "joint", image_pin],
                    pair.PROFILES["joint"], pair.DECODED_LIMIT)
        try:
            pair.open_pair(image, data, image_pin, pair.digest(data), manifest, source, "joint")
        except ValueError as error:
            if extra != 1 or str(error) != "artifact exceeds pair budget":
                raise
        else:
            if extra:
                raise RuntimeError("accepted one byte over decoded pair limit")
        print("decoded pair boundary", pair.DECODED_LIMIT + extra, "encoded", len(image) + len(data))
    refused("cross-runtime packet", lambda: check(pair.encode([source, "joint", "0" * 64], entries)))
    result = subprocess.run([sys.executable, "-IB", lab.__file__, "combined", str(graph),
                             evidence_pin, "--damage-joint"], capture_output=True, timeout=90)
    if (result.returncode != 1 or b"paced:" not in result.stdout or b"suite:" not in result.stdout
            or b"combined headless checks passed" in result.stdout
            or b"wrong local artifact or digest" not in result.stderr):
        raise RuntimeError("late failure control did not reach the expected boundary")
    print("damaged Joint refused after Paced and Suite; combined success absent")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
