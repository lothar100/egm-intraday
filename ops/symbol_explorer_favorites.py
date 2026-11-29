"""Bounded private preferences. Not trading state or part of offline proof."""
import fcntl
import json
import os
import secrets
import stat
import time

from omarchy_paper_launcher import home_and_xdg, need, read, stable, tree_dir

KEYS=("paper:test","stock:aapl","stock:msft","crypto:btc-usd","crypto:eth-usd")
NAME="favorites.json"
LOCK="favorites.lock"
MAX=1024


def decode(raw):
    def distinct(fields):
        obj={}
        for k,v in fields:
            if k in obj: raise ValueError("Duplicate preference field.")
            obj[k]=v
        return obj
    return json.loads(raw,object_pairs_hook=distinct)


def home():
    _,config,_,_=home_and_xdg()
    return config/"egm-paper-symbol-explorer"


def key_list(r):
    need(isinstance(r,list) and len(r)<=len(KEYS) and all(type(v) is str and v in KEYS for v in r) and
         len(set(r))==len(r),"Invalid bounded list of known favorite symbols.")
    return r


def from_dir(fd):
    try: raw=read(NAME,MAX,True,dir_fd=fd)
    except FileNotFoundError: return []
    doc=decode(raw)
    need(type(doc) is dict and set(doc)=={"schemaVersion","keys"} and type(doc["schemaVersion"]) is int and
         doc["schemaVersion"]==1,"Invalid Explorer preference version.")
    return key_list(doc["keys"])


def capture():
    try:
        with tree_dir(home(),False) as target:
            if target is None: return (), True
            stable(*target)
            keys=from_dir(target[1])
            stable(*target)
            return tuple(keys), True
    except (OSError, ValueError, TypeError):
        return (), False


def payload(keys,persistent):
    return json.dumps({"schemaVersion":1,"keys":list(keys),"persistent":persistent},separators=(",",":")).encode()


def receipt(raw):
    doc=decode(raw)
    need(type(doc) is dict and set(doc)=={"schemaVersion","kind","changes"} and
         type(doc["schemaVersion"]) is int and doc["schemaVersion"]==1 and
         doc["kind"]=="symbolExplorerPreferenceChanges" and type(doc["changes"]) is list and
         len(doc["changes"])<=len(KEYS),"Unrecognized bounded Explorer preference receipt.")
    changes={}
    for row in doc["changes"]:
        need(type(row) is dict and set(row)=={"key","favorite"} and type(row["key"]) is str and
             row["key"] in KEYS and row["key"] not in changes and type(row["favorite"]) is bool,
             "Unrecognized Explorer favorite edit.")
        changes[row["key"]]=row["favorite"]
    return changes


def save(changes):
    if not changes: return
    with tree_dir(home(),True) as target:
        path,fd=target
        lease=os.open(LOCK,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK,0o600,dir_fd=fd)
        try:
            hold=os.fstat(lease)
            need(stat.S_ISREG(hold.st_mode) and hold.st_nlink==1 and hold.st_uid==os.getuid() and
                 stat.S_IMODE(hold.st_mode)==0o600,"Favorites lock was not a private ordinary file.")
            until=time.monotonic()+1
            while True:
                try:
                    fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic()>=until: raise
                    time.sleep(.02)

            def consistent():
                stable(path,fd)
                bound=os.stat(LOCK,dir_fd=fd,follow_symlinks=False)
                need((hold.st_dev,hold.st_ino)==(bound.st_dev,bound.st_ino),"Favorites lock was replaced.")

            def existing():
                try:
                    s=os.stat(NAME,dir_fd=fd,follow_symlinks=False)
                    return s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns
                except FileNotFoundError:
                    return None

            consistent()
            prior=existing()
            keys=set(from_dir(fd))
            for k,marked in changes.items():
                if marked: keys.add(k)
                else: keys.discard(k)
            output=json.dumps({"schemaVersion":1,"keys":[k for k in KEYS if k in keys]},separators=(",",":")).encode()+b"\n"
            leaf=".favorites-"+secrets.token_hex(12)
            temporary=os.open(leaf,os.O_WRONLY|os.O_EXCL|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600,dir_fd=fd)
            try:
                with os.fdopen(temporary,"wb") as stream:
                    stream.write(output);stream.flush();os.fsync(stream.fileno())
                consistent()
                need(existing()==prior,"Favorites file changed during update.")
                os.replace(leaf,NAME,src_dir_fd=fd,dst_dir_fd=fd)
                os.fsync(fd)
            finally:
                try: os.unlink(leaf,dir_fd=fd)
                except FileNotFoundError: pass
        finally:
            os.close(lease)
