# Robinhood data access

Public documentation checked November 23, 2026. The catalog records what Robinhood advertises to external clients. Tool schemas, actual entitlements, timestamps and live behavior remain unverified. No Robinhood account has been connected.

## Market and research data

| Data | Documented route | What to verify |
| --- | --- | --- |
| Equities | Trading MCP quotes, Level 2 book snapshots, OHLCV history and eligibility. The advertised batch limits are 20 symbols for quotes and four for Level 2. | Source time, venue and coverage by session, minimum historical interval, corrections, and whether status is sufficient to detect a halt. |
| Indexes | Trading MCP symbol lookup, quotes and historical values. | Timestamp, coverage and rights to store data for replay. |
| Equity options | Trading MCP chains, contract lookup, quotes and OHLC history. | Coverage, session, quote age, contract identity and permissions. |
| Crypto | Trading MCP pairs and bid, ask and mark snapshots. The separate Crypto Trading API exposes product and quote reads with permissions set by key. | Which route provides timestamps, executable size information and useful coverage. Neither API route has been measured. |
| Fundamentals and event context | Trading MCP company financials, fundamentals, earnings schedules and results, SEC filings and extracted facts, analyst ratings and some disclosures. | Availability time of each revision so historical replay only sees what was known at each decision. |
| News and transcripts | Robinhood's current list marks its equity news and earnings transcript tools as built-in agent only. | Find a licensed external source if these are needed, and verify point-in-time coverage. |
| Screening and charts | Trading MCP technical indicators, scanner filter and result data, saved scans, watchlists, and external Legend chart data, indicators and layouts. | Distinguish public market observations from saved account preferences and settings. |
| Futures | Robinhood Legend displays CME futures data. The external MCP tool list has Legend chart reads but gives no explicit coverage of futures contracts. | Ask whether the chart tool supports futures symbols or whether another official data route is available. |
| Event contracts | Robinhood displays markets and contracts on its consumer surfaces. The external Trading MCP tool list has no dedicated event-contract data tools. | Ask whether there is an official programmatic route and what data it covers. |

Sources: [Trading MCP tool list](https://robinhood.com/us/en/support/articles/trading-with-your-agent/), [Crypto API permissions](https://robinhood.com/us/en/support/articles/crypto-api/), [Crypto API reference](https://docs.robinhood.com/crypto/trading/), [Robinhood product announcement](https://robinhood.com/newsroom/hood-summit-2026/).

### Published read inventory by tool family

| Family | Data items listed for external agents |
| --- | --- |
| Account and portfolio | Accounts, portfolio snapshot and buying power, aggregate and per-trade realized P&L, margin eligibility, trade approval setting and approval history. |
| Symbol lookup and watchlists | Company name to symbol lookup, own watchlists and items, options watchlist and popular lists. |
| Market data and research | Equity history, fundamentals, financial statements, depth snapshots, technical indicators, earnings history and calendar, index lookup/quotes/history, SEC filing index/content/facts/fact catalog, politician disclosures and analyst ratings. |
| Equity | Quotes, tradability including fractional eligibility, current positions, tax lots and order history. |
| Options | Trading eligibility, chains, contract lookup, quotes, historical bars, positions and order history. |
| Crypto | Supported pairs, quotes, open positions, order history, onboarding status and tax lots. |
| Scans and alerts | Saved scans, scanner filter specs, returned data points, preview and live scan results, saved alerts and triggered alerts. |
| Advanced orders and Legend | Advanced order types and history. Legend chart data, chart indicators, indicator catalog and layouts. |

Separate tools cover order review, placement, cancellation, option exercise and changes to saved settings. They do not establish a market data grant. The documented UI also shows bid, ask and venue information for some equity quotes, CME data in Legend, and a public event-market display. Those displays have no verified export or capture rights for this project. [Tool catalog](https://robinhood.com/us/en/support/articles/trading-with-your-agent/), [equity market data](https://robinhood.com/us/en/support/articles/using-market-data/), [Legend feed sources](https://robinhood.com/us/en/support/articles/market-data-sources-for-robinhood-legend/), [event markets](https://robinhood.com/us/en/prediction-markets/).

### Named tool coverage

Coverage is bounded to the official sources checked on November 23, 2026. The combined Robinhood help catalog lists **98 tools**. All 98 are mapped below: 62 reads or query-style operations marked external, 34 other operations marked external, and 2 built-in-only reads. The four banking and card reads are accounted for in the source count. Their availability under this project's intended Trading MCP grant is unknown. Query-style classification comes from the public descriptions and does not guarantee how a tool behaves. Actual tool availability, response schemas and entitlements have yet to be measured. [Combined tool catalog](https://robinhood.com/us/en/support/articles/trading-with-your-agent/).

| Family | External reads and query-style tools | External previews, transactions and settings | Built-in-only reads |
| --- | --- | --- | --- |
| Account and portfolio | `get_accounts`, `get_portfolio`, `get_realized_pnl`, `get_pnl_trade_history`, `search`, `get_limited_margin_upgrade_info`, `get_trade_approvals`, `get_trade_approval_setting` | `decline_trade_approval` | — |
| Watchlists | `get_watchlists`, `get_watchlist_items`, `get_option_watchlist`, `get_popular_watchlists` | `create_watchlist`, `update_watchlist`, `follow_watchlist`, `unfollow_watchlist`, `add_to_watchlist`, `remove_from_watchlist`, `add_option_to_watchlist`, `remove_option_from_watchlist` | — |
| Market and research | `get_equity_historicals`, `get_equity_fundamentals`, `get_financials`, `get_equity_price_book`, `get_equity_technical_indicators`, `get_earnings_results`, `get_earnings_calendar`, `get_indexes`, `get_index_quotes`, `get_sec_filing_index`, `get_sec_filing`, `get_sec_filing_facts`, `get_sec_filing_facts_catalog`, `get_index_historicals`, `get_politician_trades`, `get_equity_analyst_ratings` | — | `get_equity_news`, `get_earnings_transcript` |
| Equity | `get_equity_positions`, `get_equity_tax_lots`, `get_equity_quotes`, `get_equity_orders`, `get_equity_tradability` | `review_equity_order`, `place_equity_order`, `cancel_equity_order` | — |
| Options | `get_option_level_upgrade_info`, `get_option_chains`, `get_option_historicals`, `get_option_instruments`, `get_option_quotes`, `get_option_positions`, `get_option_orders` | `review_option_order`, `cancel_option_order`, `place_option_order`, `exercise_option`, `cancel_option_exercise` | — |
| Crypto | `get_currency_pairs`, `get_crypto_quotes`, `get_crypto_positions`, `get_crypto_orders`, `get_crypto_account_onboarding_info`, `get_crypto_tax_lots` | `preview_crypto_order`, `place_crypto_order`, `cancel_crypto_order` | — |
| Scanners | `get_scans`, `get_scanner_filter_specs`, `run_scan`, `get_scanner_datapoints`, `preview_scan` | `create_scan`, `update_scan_filters`, `update_scan_config` | — |
| Alerts | `get_alerts`, `get_alert_log` | `create_alert`, `update_alert`, `delete_alert`, `mark_alerts_read` | — |
| Advanced orders | `get_advanced_orders` | `place_advanced_order`, `cancel_advanced_order`, `review_advanced_order` | — |
| Legend | `get_legend_charts`, `get_legend_indicators`, `get_legend_indicator_catalog`, `get_legend_layouts` | `set_legend_chart_settings`, `add_legend_indicator`, `update_legend_indicator`, `remove_legend_indicator` | — |
| Banking and cards | `get_credit_card_account`, `get_credit_transactions`, `get_bank_accounts`, `get_banking_transactions` | — | — |

The Legend row contains external-only tools, including chart data and layout settings. Equity order reviews, option order reviews, crypto previews and advanced order reviews appear with the other operations above. The review labels do not certify what an authenticated invocation can do. [Tool catalog](https://robinhood.com/us/en/support/articles/trading-with-your-agent/).

### Crypto API fields that affect replay

| Read capability | Fields shown in the public reference | Gap to verify |
| --- | --- | --- |
| Best quote, v1 | Pair, price, bid and ask with spreads included, spread fields and a timestamp. | Timestamp origin, granularity, freshness and whether the price applies at the desired size. |
| Best quote, v2 | The sample shows pair, bid and ask from partner exchanges. | The sample omits the quote timestamp. The request-signing timestamp does not establish market-data age. |
| Estimated price, v1 and v2 | Side and size specific estimates with timestamps. V2 includes a fee estimate and estimated total cost or credit. | Timestamp origin, permission for the estimate endpoint, and differences between estimates and actual fills. |
| Trading pairs, v1 and v2 | Pair metadata, price and size increments, and trading constraints. The v2 sample includes API tradability. | Whether a status change is timely enough for an operational halt check. |
| Account reads | Crypto account, holdings and order information have their own documented permissions. | Confirm the exact grant, account boundaries and field meanings if the risk ledger later needs this data. |

The Crypto API reference lists 100 requests per minute per account and a burst figure of 300. It also says the limits may vary by endpoint and service conditions. These figures give no guarantee about freshness or continuous coverage. [Crypto API reference](https://docs.robinhood.com/crypto/trading/), [key permissions](https://robinhood.com/us/en/support/articles/crypto-api/).

The same public reference includes **16 versioned operations** in its endpoint tables. Each row below maps the operation in both versions. Paths start with `/api/v1/crypto/` or `/api/v2/crypto/`. Account and order reads require their own permission. No placement or cancellation permission is needed for market-data discovery. [Crypto API reference](https://docs.robinhood.com/crypto/trading/), [key permissions](https://robinhood.com/us/en/support/articles/crypto-api/).

| Operation | v1 path suffix | v2 path suffix | Disposition |
| --- | --- | --- | --- |
| Get accounts | `GET trading/accounts/` | Same | Private account data. V2 documents account status, buying power and fee tier. |
| Get holdings | `GET trading/holdings/` | Same | Private holdings quantities, scoped by account in v2. |
| Get orders | `GET trading/orders/` | Same | Private order records. Confirm execution fields before using for reconciliation. |
| Get pairs | `GET trading/trading_pairs/` | Same | Product metadata, under the products permission. |
| Best quote | `GET marketdata/best_bid_ask/` | Same | Price data. Timestamp coverage differs in the public examples. |
| Estimated price | `GET marketdata/estimated_price/` | `GET trading/estimated_price/` | Side and size estimate. Confirm exact grant and timestamp semantics. |
| Place order | `POST trading/orders/` | Same | Changes account state. Outside data discovery. |
| Cancel order | `POST trading/orders/{id}/cancel/` | Same | Changes order state. Outside data discovery. |

The v1 and v2 sample clients also show a single-order lookup at `GET trading/orders/{id}/`. It is accounted for as a code-sample item outside the 16 operation tables. Confirm support and schema before using it. [Crypto API reference](https://docs.robinhood.com/crypto/trading/).

## Account data and scope

Robinhood's external agent onboarding says Trading MCP can read across a user's Robinhood accounts and can trade within the dedicated Agentic account. The tool list covers positions, buying power, orders, tax lots, realized P&L and trade approvals. Watchlists, scans, alerts and charts also contain saved account settings. The same product help page lists banking and card tools. Robinhood separately documents a Banking MCP connection for authorized agentic virtual cards, including details and activity. The listing alone does not establish which banking reads a Trading MCP grant would provide. Market research has no need for banking or card records. [Trading onboarding](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/), [combined tool list](https://robinhood.com/us/en/support/articles/trading-with-your-agent/), [Banking MCP onboarding](https://robinhood.com/us/en/support/articles/agentic-credit-card/)

For a standalone Trading MCP client, ask Robinhood to clarify in writing whether the project's proposed client and runtime require separate consent. Robinhood publishes both an external agent onboarding route and terms concerning use of the API package. Robinhood's separate Crypto Trading API has its own documented enrollment and key permissions. [Third-party connections](https://robinhood.com/us/en/support/articles/third-party-connections/), [Customer Agreement, §29.1](https://cdn.robinhood.com/assets/robinhood/legal/Robinhood-Customer-Agreement.pdf), [Crypto API setup](https://robinhood.com/us/en/support/articles/crypto-api/)

Robinhood also offers user downloads outside the APIs. Brokerage and retirement activity CSVs, statements and trade confirmations may help reconcile a future ledger. The standard activity CSV omits crypto, futures and spending activity. Tax documents and personal-data downloads are separate. Use a deliberately selected, redacted export if offline reconciliation is needed. These are account records with different coverage and delays from market data. [Reports and statements](https://robinhood.com/us/en/support/articles/finding-your-reports-and-statements/), [tax documents](https://robinhood.com/us/en/support/articles/how-to-access-your-tax-documents/), [personal-data downloads](https://robinhood.com/us/en/support/articles/managing-your-personal-data/)

| User-facing record | Documented route and scope |
| --- | --- |
| Account activity report | Brokerage and retirement transaction CSV. Published exclusions apply. |
| Account statements | Monthly or quarterly PDF when available. |
| Trade confirmations | Individual transaction details in account history. |
| Realized gain and loss report | Account and year selected through support. A CSV can be requested. |
| Tax forms | Tax Center for documented forms, including applicable consolidated forms. |
| Personal data download | Account privacy request. Availability and the exported fields can differ from the APIs. |

Six record families are mapped across three sources checked November 23, 2026:

- **4 of 4 record families:** activity reports, statements, confirmations and realized gain/loss. Coverage exclusions apply to the activity CSV. [Reports and statements](https://robinhood.com/us/en/support/articles/finding-your-reports-and-statements/).
- **1 of 1 record family:** tax forms, including applicable consolidated and separate forms. The forms available depend on account type and reportable activity. [Tax documents](https://robinhood.com/us/en/support/articles/how-to-access-your-tax-documents/).
- **1 of 1 record family:** personal data export. The published scope is limited and the actual download fields are unverified. [Personal-data downloads](https://robinhood.com/us/en/support/articles/managing-your-personal-data/).

## Suggested order of access checks

1. Identify whether Robinhood offers market-only permissions for the MCP route. If the provider only offers the broader access described in onboarding, review that permission with the user before account sign-in. For the direct Crypto API, the first data check can be scoped to quote and product reads.
2. For the MCP route, if authorized, first inspect the available tool names and schemas with `tools/list`. This step establishes the interface exposed to this client. [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)
3. For each approved market data route, measure a small sample for source and receive timestamps, exchange/session coverage, bid and ask, size, gaps and reconnect behavior, provider throttling, quote age and response latency. Confirm storage and replay rights and document any unavailable fields. The current docs do not establish continuous sequenced updates or suitability for a seconds-to-minutes decision window.

Credentials belong in the provider sign-in or a local secret store. Account data and credentials stay outside the synthetic fixtures, project documentation, Git and model prompts.

## Questions for Robinhood support

- Is there a supported way to read equity, option, index and research data with a market-only grant that excludes brokerage and banking records and order actions?
- For a private single-user client running locally, which permissions or written approval apply? Which data can be retained locally for replay, and for how long?
- Is there an official feed with continuous updates, quote timestamps, halt status and recovery after disconnect? Is there a supported data route for futures or event contracts?

For the external agent route, Robinhood documents disconnecting the MCP client and says agent access can be revoked. Its agreement distinguishes revocation from cancellation of already received instructions. For the direct Crypto API, Robinhood documents disabling or deleting the key. Verify the effective grant and the revocation control if either route is later authorized. [MCP onboarding](https://robinhood.com/us/en/support/articles/onboarding-an-external-agent/), [Agentic Account Agreement](https://cdn.robinhood.com/assets/robinhood/legal/account_scope_agentic_brokerage_agreement.pdf), [Crypto API reference](https://docs.robinhood.com/crypto/trading/).

The current first-step recommendation is the separate Crypto API **Read crypto quotes** grant only, not Trading MCP. The [offline fixture contract and credential gate](egm/robinhood-crypto-quote-fixture.md) document the sandboxed preparation, missing timing evidence, and explicit owner/secure-host approval needed for any real quote probe.
