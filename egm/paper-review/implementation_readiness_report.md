# Implementation readiness

Three fresh reviewers read the detailed plan and its seven linked files. Readiness and codebase reviewers used the implementation-readiness standard. The codebase reviewer also inspected the project and SDK configuration. The cited line numbers refer to the frozen design.

| ID | Severity | Lines | Reviewer finding |
| --- | --- | --- | --- |
| R9-1 | Major | 85, 96–109, 133–135 | Isolate the compatible reader extraction and run baseline tests first. Wire the new CLI when the parser, processor, writer and acceptance test can run together. |
| R9-2 | Major | 85, 125–135 | A legacy quote file can be named paper. Select mode using the entire argument shape and test both forms. |
| R9-3 | Major | 96–109, 129 | For a conflict that changes orderId, the emitted snapshot could identify the original or attempted order. Define the attempted target and link back by originalIndex. |
| R9-4 | Major | 107–109, 123, 135 | Two timezone runs cannot expose a consistent CRLF or property-order bug. Test raw LF and nested/top-level key order. |
| K9-1 | Major | 85, 125–135 | Cover the legacy paper filename, exact help output and malformed paper usage as explicit compatibility checks. |
| K9-2 | Major | 85–109, 133 | Add a buildable reader-refactor checkpoint before the paper feature. |
| K9-3 | Major | 107, 123–130 | Define quoteResult as the existing camel-case wire string and verify it for each action’s quote anchor. |
| K9-4 | Major | 87, 109, 130 | Specify exact retained prefix, action IDs, diagnostic location and exit for late malformed quotes and past-EOF anchors. |
| K9-5 | Major | 133–135 | global.json permits SDK roll-forward. Record and explicitly check 10.0.401 for the baseline comparison. |
| S9-1 | Major | 130 | Empty actions and tied anchors are valid. Specify success and completion separately from preflight and runtime failures. |
| S9-2 | Nit | 111 | Mark the seven accepted actions as expected behavior pending implementation. |
| S9-3 | Nit | 105 | Remove duplicated database scope text. |
