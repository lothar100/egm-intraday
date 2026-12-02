# Private synthetic shadow advisory regression

From a clean checkout in an authorized **Linux x64 no-IP sandbox**, with a local
.NET 10 SDK and Python 3.11 or newer:

    python3 -I -B tests/shadow_advisory/run_offline.py --dotnet /absolute/local/dotnet --out /absolute/new/evidence

Choose a physical installed dotnet host and a new evidence directory outside
the checkout. This check requires inherited IPv4 and IPv6 socket denial and
will not set up networking, download dependencies, or choose a tool for you.
It was qualified with SDK 10.0.403. It uses an empty package feed and private
build directories; no preexisting build or historical output is needed.

The check builds the real checkout Replay, default and private Preview, and
a separate reflection witness. It regenerates the recorded rule evidence and
runs two actual native publishers over the independently pinned source files.
The 14 local cases use owned pipes and exercise the actual validated native
projection and the private read-only advisory view. Default and opted builds
also exercise the existing headless advisory route and compare its exact bytes.

This is a nested opt-in regression, not part of the ordered offline suite.
It does not launch GTK, connect an account, request advice, place a real trade,
make a live forecast, or qualify an app package. Inspect the retained process
terminals if it stops; no completed marker is emitted before the proof closes.
