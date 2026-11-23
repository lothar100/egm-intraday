# Exposure-limit rehearsal evidence

.NET SDK 10.0.401 built the Release CLI offline with zero warnings. Astra and two fresh-context reviewers examined exposure transitions, policy parsing and output routing. The CLI verifier independently folded action records read back from disk.

With three units held, a two-unit buy exceeded the four-unit cap and left holdings and working exposure unchanged. A one-unit buy at the same quote succeeded. A pending cancellation retained its reservation through another partial fill. Confirming cancellation released one unit. The sale of four then closed the position. Only four accepted fills counted. Cash movement is a separate paper-ledger calculation based on fills. The risk report has no price or cash fields. Replay starts empty on each invocation. Repeating the run in two time zones produced identical saved bytes.

The synthetic risk report SHA-256 was `86a17d217579f82bc9f19022a251d1443aca6244cc310a201f797c2d2a30c025`. The existing paper, cash and ledger-verification suites passed, including legacy quote replay output checks.

From the project directory:

```sh
dotnet restore src/Egm.Replay --source "$PWD/fixtures"
dotnet build src/Egm.Replay -c Release --no-restore
dll=src/Egm.Replay/bin/Release/net10.0/Egm.Replay.dll
dotnet "$dll" paper fixtures/synthetic-quotes.jsonl --scenario fixtures/synthetic-paper-scenario.json --max-quote-age-ms 250 > paper-ledger.jsonl
python3 tests/verify_paper.py "$dll" paper-ledger.jsonl
python3 tests/verify_cash_report.py "$dll"
python3 tests/verify_ledger.py "$dll"
python3 tests/verify_risk_rehearsal.py "$dll"
```

All inputs were local and synthetic. Brokerage, live market data and restart from a saved position remain unverified.

## Independent cloud verification

Rebuilt from the SHA-verified handoff on the exact source tree of `95039d608b9d9231da724c424ac72d9b234aaf30` with .NET SDK 10.0.403 and runtime 10.0.14. Restore used only local SDK reference packs and an empty local package feed. No external network sockets were permitted during this run. Release built with warnings treated as errors: zero warnings and zero errors. Quote replay passed all 23 expected rows and nine malformed inputs; paper execution, cash reporting, saved-ledger verification and risk rehearsal passed. Quote audit SHA-256 starts `3769f9d0`, paper ledger `6f12ebfd`, cash receipt `1a5a373f` and verification receipt `714af4ab`. The full risk report digest above is asserted, not merely printed. The risk suite also checks report field names and order, input pins, quote results and exposure against an independent fold.
