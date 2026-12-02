# Offline owned quote handoff

This is a test-only Python child to .NET owner proof; it does not fetch market data or provide a live launcher. It does not run Omarchy, a chart, native trading code, a model, a real signer, or an HTTP client. The strict Python pilot parses the already checked-in artificial response exactly once. The .NET side validates only the new normalized packet; provider source age remains unknown and the local tick is stamped at accepted handoff, not HTTP receipt.

Run the isolated check from a clean checkout with the approved physical .NET 10.0.403 host, managed no-IP runner, pinned system Python, and a new private output root outside the checkout:

    bash tests/owned_quote_handoff/run_offline.sh /absolute/dotnet /absolute/noip.py /new/private/output

The proof uses one serial owner, six real child launches, concurrent bounded anonymous-pipe reads and actual exit receipts. One child delivers partial and complete bytes with pipes open, stdout-only EOF, and dual EOF before it actually exits. No early state or decoder advance is allowed. Other children distinguish successful no-sample, superseded attachment, exclusive deadline, nonzero terminal, and trailing bytes. The former CLI/diagnostic evidence must match its independent synthetic report. No files are created in source or ordinary project build output.
