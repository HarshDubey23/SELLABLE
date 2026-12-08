# One certified payment: engineering milestone 1

This is a **simulation** of one purchase, not a payment integration or an implementation of AP2, in-toto, or Rekor. It turns the example requested in the research discussion into executable checks. Run `python demo.py` and `python -m unittest -v` (Python 3.10+; `cryptography` is required).

## Concrete input

| Field | Value |
| --- | --- |
| Mission | `mission-001`, user `user-001`, INR 3,000 cumulative ceiling, valid through `2027-01-07T00:00:00Z` |
| Proposed action | Buy one `BOOK-1` from `merchant-demo` for INR 1,499 |
| Trusted catalog snapshot | `BOOK-1` costs INR 1,499 at `merchant-demo`; SHA-256 of canonical snapshot is bound to the certificate |
| Checkout mandate | User signs the exact mission ID, merchant, SKU, quantity, amount, currency, checkout nonce, and catalog hash |
| Policy | `policy-v1`: merchant and SKU match catalog, price and currency match, amount <= remaining mission budget, mandate unexpired, nonce unused |
| Starting certifier state | INR 0 reserved, sequence 0, empty used-nonce set |
| Provider request | The same action plus certificate, with `checkout-001` as the idempotency key |

All names and money are fictional. INR amounts are integer minor units in the code (`149900` paise = INR 1,499). No network payment is made.

## Verification and execution

1. The untrusted agent proposes the action. The checkout mandate is signed by a user key unavailable to the executor. The example uses a fixed clock and generated test keys.
2. The certifier verifies the user signature, exact action binding, expiry, catalog price and hash, policy version, remaining cumulative budget, and unused nonce. It atomically reserves INR 1,499 and increments its sequence, then signs a certificate over the action, mandate hash, catalog hash, policy, sequence, and ledger total.
3. The gateway verifies the certifier signature and exact action and nonce before the mock provider accepts the order. Provider idempotency prevents a second order for the same key.
4. The certifier records the certificate as an audit event. Reconciliation compares provider orders to certified events and reports any order without a matching certificate.

### What is guaranteed before dispatch

**Under the assumptions below**, a request through the trusted gateway cannot dispatch this payment without a valid certificate for this exact action. The certifier will reject a changed amount, merchant, SKU, catalog hash, expired mandate, replayed nonce, or spend beyond its own ledger. A certificate attests to a policy decision at issuance; it does not guarantee provider delivery, truthful catalog data, or that the purchase matches the user's intent.

### What the audit can detect afterward

The demo deliberately bypasses the gateway and calls the provider directly for a second order. Reconciliation reports that provider order as `uncertified`. This is **detection after execution**, not prevention or reversal. The audit requires a complete, independently obtained provider order feed and an audit log the executor cannot erase or rewrite. This prototype's in-memory log is only an illustrative stand-in; a witnessed append-only log and durable certifier state are later engineering work. A forged or omitted provider feed, collusion, or missing witness can hide a bypass.

## Expected run

| Attempt | Expected result |
| --- | --- |
| Valid purchase `checkout-001` | One certified order for INR 1,499; certifier total INR 1,499 |
| Replay `checkout-001` at certifier | Rejected as used nonce; no new reservation |
| Change amount to INR 1,999 using original mandate | Rejected because mandate no longer matches action |
| Bypass gateway with `checkout-bypass` | Mock provider accepts; audit flags an uncertified order |

The code and tests assert these outcomes. The example isolates the incremental value of certificate custody and an independent nonce and spend ledger over executor-owned checks. It does not yet measure performance or compare against a hardened baseline; those are next milestone experiments.

## Trust and scope

The user key and its approval ceremony, catalog publisher, policy choice, certifier code/key/state, gateway enforcement, provider idempotency, clock, and reconciliation feed are trusted. The executor can propose or alter actions and can bypass the gateway in the negative case. Signatures prove key possession, not user understanding. A certifier rollback requires durable state and witnessed checkpoints to detect; this first example does **not** solve it. In a real deployment, the gateway or payment provider would need to enforce certificates for prevention against a compromised executor with direct provider credentials.

The immediate engineering follow-up is to split the certifier and gateway into separately credentialed processes with durable atomic state, add witnessed audit checkpoints and provider feed reconciliation, then run the same example against interrupted execution and rollback. This is a research sketch, not a security certification.
