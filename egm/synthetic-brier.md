# Check matched synthetic Brier arithmetic

Generate the exact published barrier evidence, then score the separate authored teaching fixture:

```sh
dotnet "$dll" synthetic-barrier-labels fixtures/synthetic-barrier-study-v1.json \
  fixtures/synthetic-barrier-plan-v1.json > "$barrier_report"
dotnet "$dll" synthetic-brier-score fixtures/synthetic-barrier-forecasts-v1.json "$barrier_report"
```

This tests **arithmetic, timing, binding, and missingness**. The supplied distributions are authored examples, not predictions, training results, calibration data, or records of a provider response. There is no link to the independent probability receipt demo. There are no actions, fills, profit estimates, rankings or claims of performance.

## Matched evidence

The scorer accepts only the original hard-pinned bytes of the published barrier report with its exact study, plan and protocol. Passing a new hash for an edited outcome cannot make it original. Every forecast row must individually match an original session ID and observer-response tick. Order within the forecast fixture is immaterial; missing or duplicate cases are invalid, not abstentions. The input is a strict JSON object bounded to 32 KiB; the fixed report is bounded to 16 KiB. Output includes hash of exact authored forecast bytes. There is no claim those forecasts were blinded or independently timestamped.

Forecast vectors represent target first, stop first, and timeout, in exact integer millionths summing to 1,000,000; explicit null means abstain. A row must have both a known label and a vector to be scored. Each otherwise valid row is retained in exactly one of four categories: scored, resolved but abstained, unresolved with a vector, or unresolved and abstained. A noneligible row has null scores for **both** vectors. No imputed result, penalty, or zero enters a matched average. The benchmark is a fixed declared vector `[250000,250000,500000]`, not an estimated market base rate. It is scored on exactly the same rows as the authored vector.

For a row, subtract the one-hot outcome (one million for its class, zero for the others) from the forecast in millionths; square and sum the three differences. The Brier value divides that integer by 10¹². There is no division by three and no extra factor of one half. The complete report keeps exact rational means, with a common denominator of **scored rows × 10¹²**, per split and overall. Empty subsets have null means, not zero.

Of 16 fixture rows, 6 are scored (3 target, 1 stop, 2 timeout), 1 is resolved with an authored abstention, 8 have an unresolved outcome but a vector, and 1 is both unresolved and abstained. Supplying `[500000,300000,200000]` wherever the fixture does not abstain yields score numerator 3,880,000,000,000; the fixed benchmark gives 4,250,000,000,000. Both are over 6,000,000,000,000. These numbers check the example, not whether one approach should be preferred or whether any signal is calibrated. The offline suite also tests zero and maximal scores, no scorable overlap, time/identity mismatches and rehashed forged evidence.
