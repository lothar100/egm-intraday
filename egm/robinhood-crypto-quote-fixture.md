# Robinhood quote-only preparation with local fixtures

This is an offline decoder for two deliberately small **synthetic** Robinhood Crypto best-price response shapes. It does not authenticate, send a request, operate on an account, generate a key/signature, or provide a generic REST client. It does not change the paper engine, the historical-data track, or strategy authority.

## Minimum provider scope, not connected

The [Robinhood Crypto Trading API help](https://robinhood.com/us/en/support/articles/crypto-api/) lists a separate **Read crypto quotes** action for both versions. This is the proposed grant for a first finite quote probe; products, accounts, balances, holdings, orders, order review/placement/cancellation and every other scope are excluded. Having a Robinhood account is not a grant. No key or access is in use.

The [external Trading MCP onboarding](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/) describes broad account access and trade capability in an Agentic account. A local allowlist is not a narrower Robinhood provider grant. Do not connect Trading MCP for this quote-only slice, or substitute unofficial stock APIs.

The [official API reference](https://docs.robinhood.com/crypto/trading/) shows these distinct market data responses:

| Version | Best-price result | Timing limit |
| --- | --- | --- |
| v1 | Partner market-maker best bid/ask inclusive of spreads, plus reported price and spread fields. | The documented result has a timestamp field. Its source-clock semantics and freshness are not established. |
| v2 | Partner-exchange bid/ask, not adjusted for order size or fees. | The documented best-price result has no timestamp field. This is a statement about the documented shape, not every possible live response. |

Neither result verifies execution or executable size. It supplies no source-sequence continuity, actual local receipt, market-open status, or live compatibility for this project. An authentication timestamp is request time, not quote time.

## Run the strict fixture contract

```sh
python3 ops/inspect_robinhood_quote_fixture.py fixtures/synthetic-robinhood-crypto-quote-v1.json
python3 ops/inspect_robinhood_quote_fixture.py fixtures/synthetic-robinhood-crypto-quote-v2.json
```

The 16 KiB bound applies both at local regular-file read and in-memory parse. The UTF-8 envelope is exact, with schema version 1, synthetic origin, one explicitly selected uppercase USD pair, version, and a documented-shape status-200 fixture response with exactly one matching result. Duplicate and extra fields, URI or method overrides, pagination, redirects, account/order shapes, non-200 status, malformed JSON, and cross-version drift are rejected without a quote. No special files are opened; no retry/follow-up is attempted.

The descriptor is a pure object: GET, the version-specific `/api/v1/crypto/marketdata/best_bid_ask/` or `/api/v2/crypto/marketdata/best_bid_ask/` relative path, and only the selected symbol as a query value. It describes the intended future one-read boundary, not a request, authentication proof, signing implementation or provider permission test.

The fixture profile intentionally accepts only plain documented numeric types: positive bid/ask and v1 price, nonnegative spread fields, at most 12 integer and 18 fractional digits. The tool preserves the exact numeric spelling as strings so a downstream JSON reader cannot silently round it. It does not interpret a spread's units or imply the reported price is a computed mid. Crossed prices are rejected and equal sides labeled by shape only. The optional v1 time may be omitted for a deliberate missing-clock case; if present it must be a valid explicit UTC timestamp, with up to nine fractional digits kept verbatim. Null, ambiguous/lossy times and unexpected v2 time fields fail. This is the local fixture contract, not a claim about the live wire format.

Reports always indicate unknown market status with no verified size/tradability, source event, local receipt, age, sequence or strategy result. Neither replay nor placing any order is possible through this program. Two stable outputs are produced by the offline suite: v1 SHA-256 `17cada593edaf481ee0bd276f47f5696d1a60ab383f0f4208f02c7065154bc22`, v2 `cb72ffde7fec319cc36ddd6a99d3804df81a5561ddc6435d801778be354caf98`. Fresh-context Astra reviewed scope, unverified timestamps, strict shapes and parser bounds. The tests cover these paths, malformed/tampered input, and the unsupported direct helper calls.

## Rehearse exactly one attempt (fake signer and transport)

```sh
python3 ops/rehearse_robinhood_quote_probe.py v1
python3 ops/rehearse_robinhood_quote_probe.py v2
```

Each command uses the committed `BTC-USD` fixture and a hardcoded `.invalid` origin, not the provider. The in-memory model receives concrete scripted test doubles. The fake signer returns only an anonymous object-identity ticket bound to the exact GET target; there is no key, header, algorithm or pluggable network client. A mismatch in method, origin, relative path or the one exact symbol query never reaches either fake dependency. A redirect status, a location regardless of status, or any other response destination is rejected without decoding; non-200 responses are not retried. Even an on-time 200 is rejected if the normalized fixture is malformed, crossed, a different version or a different symbol.

One logical budget starts before the fake signer and ends at 250 ms, exclusive. No response, signer overrun or late response is terminal; the body of a late reply is not decoded. These are deterministic schedule comparisons, not a measured timeout or promise of real transport cancellation. The separate fixed synthetic wall reference plus the modeled completion tick checks a v1 payload timestamp at exact nanosecond precision. The inclusive comparison window is from 1 second behind to equal to that simulated instant. Outside the window is labeled stale or future **relative to the model only**. Missing v1 timestamps and v2's undocumented clock are distinct shape-only outcomes; malformed timestamps are shape failures. No real freshness, quote age, local receipt or transport latency follows from any outcome.

The audit emits fixed field names and reason codes, logical call/timing counters and bounded-scope inputs; it does not emit headers, bodies, prices, redirect targets, ticket identities or underlying exceptions. `shapeObserved` means only that the fixture shape passed. Both report variants retain `networkRequested: false`, `signedRequest: false`, unknown market status and no replay or order readiness. `tests/run_offline.sh` includes this rehearsal and covers terminal and boundary cases.

## Separate pilot request contract (disabled launcher)

`ops/robinhood_quote_pilot.py` is not an executable client. Its command always reports a closed launcher. It accepts no options or secrets and does not read credentials from environment variables, files, or stdin. It has no HTTP adapter, URL override, proxy, retry, redirects, polling, account or order operations. The internal one-attempt contract accepts a signer and an exchange only through a trusted in-process caller; current callers are synthetic tests. The report counts adapter calls, not authenticated or transmitted requests.

The [official Robinhood API reference](https://docs.robinhood.com/crypto/trading/) documents the v1 quote host `trading.robinhood.com` and the one GET target `/api/v1/crypto/marketdata/best_bid_ask/?symbol=BTC-USD`. The UTF-8 signing input is the API key, integer Unix seconds, the exact target **including the query**, then uppercase GET, with no delimiter and no body. The signature is detached Ed25519 in standard Base64; the three authentication fields are `x-api-key`, `x-timestamp` and `x-signature`. The key shape is intentionally limited to the documented post-August-2024 issuance form `rh-api-[uuid]` in canonical lowercase. A fresh key granting only **Read crypto quotes** is the intended provider prerequisite, not any broader account scope. The provider's 30-second authentication limit is not a quote-clock or freshness guarantee.

The contract budgets 5 seconds from before signing to the end of the adapter call on a monotonic clock, with exactly the deadline excluded, and rejects late results before parsing. It passes the remaining time to the adapter; it cannot interrupt an adapter that never returns. It rejects non-200 status, redirects/location metadata, a changed destination, unexpected media/compression, a body beyond 16 KiB, malformed or crossed quotes and any pair other than BTC-USD. No inherited headers, exception strings, signatures, API keys or original bodies go into the report. A strictly validated v1 quote shape may expose only exact bid/ask, quote basis, lock state and the optional unverified provider timestamp. No real receipt, age, eligibility, size, market status, strategy result or orderability is inferred.

The normal offline suite uses a pinned public transcript to test the full request contract without adding a library requirement to the baseline suite. Where the maintained Python `cryptography` package is already installed, additionally run the [RFC 8032 §7.1](https://www.rfc-editor.org/rfc/rfc8032#section-7.1) tests and independently pinned synthetic quote signature:

```sh
python3 -B tests/verify_robinhood_quote_pilot.py --public-ed25519
```

The development cloud verified Python's `cryptography` 50.0.0 built with OpenSSL 4.0.1 and cross-checked the transcript using the installed OpenSSL 3.5.7 EVP implementation. The local .NET 10.0.403 reference libraries did not expose a public Ed25519 API. None of these observations certifies availability or policy on the separate Codex Cloud environment. Confirm an approved package/runtime there and rerun the public-vector checks before any pilot. There is no fallback dependency download or own cryptographic implementation.

Before a real launch, independently verify an isolated credential source and launcher, process/trace/log and crash-dump controls, an accurate host clock, and an end-to-end TLS adapter restricted to the pinned origin. The adapter must check hostname/certificates, refuse ambient proxy overrides, redirects and retries, enforce bounded response framing and length as bytes arrive, and cover DNS, TLS, headers and body with the launcher's hard wall deadline. Do not bypass platform allowlisting. The [current Codex Cloud guide](https://learn.chatgpt.com/docs/environments/cloud-environments) describes uninspected TCP CONNECT for private VPN destinations; that does not verify public egress to Robinhood or the signing credential path. Keep any approved signer credential path outside task-visible general storage. The launcher and limits must enforce one invocation; the internal contract is one attempt **per invocation**, not a host quota. No ordinary shell, model-readable task environment, workspace file or raw inherited descriptor is taken as proof of a verified vault. The repo contains no code to acquire or load production secrets. No account setting, pilot environment, or actual endpoint was accessed to test this contract.

## Credential gate for a separately approved pilot

Before generating a key, identify an approved signer host and storage/injection path. A normal workspace, persisted checkpoint, shell history/environment in model-visible tools, chat, repo, public URL or log is not a secret store. Use a least-privilege process identity and an approved vault/injector, or private signing service, that injects or signs without exposing key material to chat, source, tool output or general readers. Require nonexport/restricted access, log/trace redaction, controlled ownership/retention and documented disable/revoke/rotate procedures. Verify clock synchronization for the provider's short authentication window. If Dot cannot provide this, defer the cloud signer rather than using a shared directory. No generic approved Dot secret injector was verified in this preparation.

After separate approval, the owner controls the [official key setup](https://robinhood.com/us/en/support/articles/crypto-api/): generate a fresh Ed25519 key pair on the approved signer, keep its private seed there, and paste only the Base64-encoded raw public key into **Crypto account settings → Add key** on Robinhood web classic. Select only **Read crypto quotes**. Robinhood returns the API key, which also belongs only in the approved signer setup. Never paste either the API credential or private seed into chat. Do not copy/use the full trading example from the [API reference](https://docs.robinhood.com/crypto/trading/); it includes unrelated write operations. The public key is not the API key.

A later explicitly authorized probe would use one chosen pair, one quote-only GET, record what the response actually supports and retain nothing beyond the agreed permissions. This is not a feed authorization, deployment plan or trading setup. No credential generation, sign-in, mutation or provider request occurred.

## Optional local TLS wire verification (no network)

```sh
python3 -B tests/check_robinhood_quote_tls.py
```

This separate check uses Python/OpenSSL, the installed `cryptography` package and an anonymous Unix stream socket pair. Both endpoints are in the same process: there is no DNS, TCP dial, bind/listen, routing override or reachable port. Fresh synthetic certificate keys and a private test CA exist only during the check. TLS authenticates the fixed fixture hostname `egm-quote-fixture.invalid`, never the broker. The server observes the exact one signed-contract request line (including its query), with synthetic header values and the fixture Host; no response is relabeled as provider data and no header, certificate or body content is printed.

Under one absolute monotonic deadline, the verifier exchanges actual TLS records and accepts a strict fixture-only HTTP/1.1 profile: successful status, one bounded Content-Length, uncompressed JSON, exact body and orderly closure. Tests reject untrusted or wrong-host certificates before sending the GET, redirects, malformed/duplicate framing, unexpected compression, truncation, oversized or trailing data, stalled handshakes and slowly arriving headers/bodies. This intentionally does not establish provider HTTP framing, DNS/TCP/proxy reachability, secure signing/launch on Codex Cloud or the provider's clock semantics. It is not an HTTP adapter for the pilot CLI.
