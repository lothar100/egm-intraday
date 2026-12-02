# Read the saved paper book after an interrupted synthetic session

Paper Recovery is a read-only option of the isolated native hydration
rehearsal. It answers three separate questions: what saved book could be
verified, whether a saved order still has reserved units or a confirmed
cancellation, and what a separate synthetic startup quote check observed.

The rehearsal's first saved book has 3 held and 1 reserved unit while
cancellation of B is pending. The verified successor has 3 held and 0
reserved after A1 confirms cancellation. The position is still open. Both
states retain the two original fills and paused entries. A successful quote
check does not unpause entry or give the operator authority. If a requested
read is unavailable, the same viewer can show its last verified book as
historical; with no verified book the quantities are unknown, not zero.
An older valid book cannot replace a newer verified book in that viewer.

The optional fixture uses `PaperHydrationAuthority.dll recovery-status ROOT
PLAN_FILE PLAN_SHA256`. It is not a route in ordinary Replay or the
Omarchy application. Use a trusted offline .NET 10 build of the fixture,
an approved canonical private local root, and an independently selected
bounded fixture plan and digest. No prior quote/action replay or store
write occurs. The focused check takes the absolute trusted dotnet, fixture
DLL, approved empty feed config and a **new** private evidence directory:

```
python3 -I -B tests/check_synthetic_paper_recovery_status.py /absolute/dotnet /absolute/PaperHydrationAuthority.dll /absolute/empty.config /new/private/evidence
```

The check supplies copies of the actual saved synthetic state and sealed
startup quote inputs. It does not make a broker call, resume a session,
enroll real data, determine whether an engine is online, or promise
storage across machines. No installation or real GUI use is involved.
