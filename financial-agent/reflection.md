# One-Page Reflection

## What I would build differently with 3 months

The prototype validates entries but doesn't post them — there's no stateful ledger. With more time I'd add an append-only event store: each accepted entry is an immutable event, and the "current TB" is always a projection from the event log. This makes rollback, restatement, and comparative period analysis trivial, and it's how you get audit-grade traceability without bolting it on afterwards.

I'd also build the COA Mapper Agent fully. Right now, unmapped accounts go to a human queue with no suggestion. With three months I'd train a small retrieval system on historical mapping decisions (account name → COA node), so the human reviewer sees "the system suggests 6900 Other Operating Expenses with 91% confidence based on 14 similar past mappings" rather than a blank screen. This is the highest-leverage LLM application in the whole pipeline.

Finally, I'd add idempotency keys to every batch submission so re-running after a network failure never double-posts.

## Where this prototype breaks at scale

**1,000s of accounts:** The current in-memory approach works fine. The COA Mapper's name-similarity logic would need vector search instead of string matching — at 10,000 accounts, fuzzy matching is O(n) per lookup.

**Multi-entity consolidation:** Intercompany elimination becomes a graph problem (which IC payable in entity A eliminates which IC receivable in entity B). The current prototype just detects circular entries within a single batch; it has no awareness of cross-entity relationships. This requires a reconciliation agent that holds the full IC matrix, not just single-entry validation.

**Concurrent period closes:** If two entities close simultaneously and both post IC entries, there's a race condition on which side posts first. This needs distributed locking or an event-sourced design where order is enforced by the event log's sequence numbers.

## How I used AI tools

I used Claude throughout — primarily to accelerate the parts I already knew how to do rather than to make decisions I was uncertain about. Specifically:
- **Architecture doc structure:** I outlined the six sub-problems and agent topology myself, then used Claude to pressure-test the reasoning ("what failure mode am I missing?"). It surfaced the idempotency concern I'd underweighted.
- **Prototype code:** I wrote the validator logic and data model myself (this is where the domain judgment lives). I used Claude to generate boilerplate (argparse setup, the urllib request scaffolding in explainer.py) that I then reviewed and adjusted.
- **Where it led me wrong:** Claude initially suggested using a confidence threshold of 0.7 for auto-accepting COA mappings. That's too low for financial data — a 30% chance of a material misstatement mapping is not acceptable. I pushed back and landed at 0.95.

The rule I used: AI for acceleration, not for judgment on anything that touches accounting semantics or error thresholds.

## One thing I think you're underestimating

**The COA mapping problem is harder than the statement generation problem.**

Generating a balance sheet from a clean, mapped TB is trivial — it's a GROUP BY with a rollup. The genuinely hard, recurring, production-breaking problem is that every ERP exports account names differently, companies rename accounts mid-year, subsidiaries use local chart numbering, and none of this is standardised.

The assignment frames this as "combine TB with COA." In practice, the TB you receive from NetSuite and the COA your finance team maintains are written by different people with different naming conventions, and they drift apart over time. The agent that reconciles them reliably — with traceability, human override, and learning from past corrections — is the product's core IP. Everything else is plumbing.
