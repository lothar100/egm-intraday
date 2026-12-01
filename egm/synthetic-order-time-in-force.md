# Synthetic paper order-specific time in force

The sealed opt-in exercise uses one simulated order book and a fixed recorded
quote receiver clock. An actual native accepted buy binds its own immutable
deadline, limit and generation. When that exact order is still working, the
first authenticated own physical receiver at or beyond the deadline issues a
native order-specific cancellation request before any same-cut ordinary
execution notice. The request does not close the session, release a leaf,
confirm cancellation or fabricate a fill. This is not exchange TIF or a
broker/order account, not financial/production authority, and not a promise
about order execution.

Three rehearsals share the native quotes and authored ordinary actions. One
cancels at receiver equality while the source is still one tick earlier, then
the separately scripted same-cut native fill truthfully occurs while pending.
A second exercises non-price cancellation on an owned stale quote. The third
reaches the captured end before observing its deadline: native genuinely
rejects the later cancel confirmation, keeps exposure, and refuses a successor
while the old slot is working. A new generation can only occupy the slot
after actual terminal release. Outstanding units times accepted limit is a
local diagnostic reservation, not native cash, equity or buying power.

Build only `src/Egm.OrderTifEvidence` with `EgmOrderTif=true`, .NET 10
and an absolute dedicated artifacts directory outside the checkout with
last component `order-tif-optin`. The separate executable accepts only
`rehearse`, four ordered absolute path/previously authenticated SHA-256
pairs and the chosen enrolled plan as the fifth pair. Use the raw manifest
in the fixture directory. There is no ordinary Replay verb, timer, provider,
SDK installer, UI or live route.

The focused guard is `tests/check_synthetic_order_tif.py`; arguments are the
dotnet host, compiled study, compiled `tests/order-tif/ActualEdges.cs`
witness, native Replay DLL and new evidence directory. The witness observes
real pre-Apply edges in the compiled study, including genuine native
rejections and the absence of activity for malformed whole payloads.
A separate disposable native-only control proves the primitive accepts a
held order at a higher exact Ask unless the study's application limit blocks
it. Never run that control from the measured command. Existing OrderGrid,
EntryTerms, broader SessionBoundary and ordinary ABI stay separate.
