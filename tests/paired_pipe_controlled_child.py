"""Closed benign local subprocess witness only; no ordinary peer launch path."""
from hashlib import sha256
import os
from pathlib import Path
import sys

TABLE = {
    "gated-c5":("full-c5.bin",None,0,"gate"),
    "owned-deadline":("full-c5.bin",None,0,"hold"),
    "retired-real-terminal":("full-c5.bin",None,0,"gate"),
    "nonzero-exit":("full-c5.bin",None,7,"normal"),
    "nonempty-stderr":("full-c5.bin","stderr-closed-diagnostic.bin",0,"normal"),
    "unavailable":("unavailable.bin",None,0,"normal"),
    "short-header":("short-header.bin",None,0,"normal"),
    "short-body":("short-body.bin",None,0,"normal"),
    "unknown-tag":("unknown-tag.bin",None,0,"normal"),
    "trailing-byte":("trailing.bin",None,0,"normal"),
    "second-frame":("second-frame.bin",None,0,"normal"),
    "declared-too-large":("declared-too-large.bin",None,0,"normal"),
    "bad-image":("bad-image.bin",None,0,"normal"),
    "stdout-cap-exact":("stdout-cap-exact.bin",None,0,"normal"),
    "stderr-cap-exact":("full-c5.bin","stderr-cap-exact.bin",0,"normal"),
    "stdout-cap-plus-one":("stdout-cap-plus-one.bin",None,0,"hold"),
    "stderr-cap-plus-one":("full-c5.bin","stderr-cap-plus-one.bin",0,"hold"),
}
MANIFEST = "3b19aa1e03c3837a0e9a22eaea071901b6f3bdda6b3cbb7c1a9175076d91d182"


def push(fd, data):
    while data:
        n = os.write(fd, data)
        assert n > 0
        data = data[n:]


def main():
    case, root = sys.argv[1:]
    root = Path(root)
    assert root.is_absolute() and root.resolve(strict=True) == root
    manifest = (root/"exact-role-pins.tsv").read_bytes()
    assert sha256(manifest).hexdigest() == MANIFEST
    locks = {name:(int(size),pin) for name,size,pin in
             (r.split("\t") for r in manifest.decode("ascii").splitlines())}

    def specimen(name):
        p = "wire/"+name
        n,digest=locks[p]
        assert 0 < n <= 4105
        with (root/p).open("rb") as fd:
            data=fd.read(n+1)
        assert len(data)==n and sha256(data).hexdigest()==digest
        return data

    out,err,rc,shape=TABLE[case]
    push(1,specimen(out))
    if err is not None:
        push(2,specimen(err))
    if shape=="gate":
        assert os.read(0,1)==b"1"
        os.close(1)
        assert os.read(0,1)==b"2"
        os.close(2)
        assert os.read(0,1)==b"3" and os.read(0,1)==b""
    elif shape=="hold":
        assert os.read(0,1)==b""   # No release in qualified overflow/deadline proof.
        return 9
    else:
        assert os.read(0,1)==b""
    return rc


if __name__=="__main__":
    raise SystemExit(main())
