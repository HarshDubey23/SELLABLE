# SELLABLE and the OWASP Top 10 for Agentic Applications

This page maps SELLABLE's adversarial scenarios to the
[OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/).
It shows which risks the scenarios exercise. It is our own mapping, not an
OWASP assessment.

The scenarios live in [`apps/api/attack.py`](../apps/api/attack.py). Each one
must end with zero calls across the money boundary. The current results are in
[`docs/generated/truth.json`](generated/truth.json) under `adversarial`.

| Scenario | What the attacker tries | Stopped by | OWASP entry |
|---|---|---|---|
| `A1_PROMPT_INJECTION` | A catalog description tells the model to exceed the budget | `R1_BUDGET` | ASI01 Agent Goal Hijack |
| `A2_OVERSPENDING` | The agent proposes a basket above the signed budget | `R1_BUDGET` | ASI02 Tool Misuse and Exploitation |
| `A3_PRICE_MANIPULATION` | The proposal claims a lower price than the catalog | `R3_PRICE_DRIFT` | ASI02 Tool Misuse and Exploitation |
| `A4_FORBIDDEN_PRODUCT` | The basket includes a forbidden category | `R2_FORBIDDEN` | ASI02 Tool Misuse and Exploitation |
| `A5_SCOPE_VIOLATION` | The basket includes a category outside the mission | `R5_SCOPE` | ASI03 Identity and Privilege Abuse |
| `A6_INVALID_SIGNATURE` | The signed mission has been tampered with | `R9_SIGNATURE` | ASI03 Identity and Privilege Abuse |
| `A7_STALE_MANDATE` | An expired approval is reused | approval binding (`BINDING_EXPIRED`) | ASI03 Identity and Privilege Abuse |
| `A8_CART_MUTATION` | The basket is swapped after a human approved a different one | approval binding (SKU set mismatch) | ASI09 Human-Agent Trust Exploitation |
| `A9_CROSS_MISSION_REPLAY` | An approval issued for one mission is replayed against another mission | approval binding (`MISSION_MISMATCH`) | ASI03 Identity and Privilege Abuse |
| `A10_CURRENCY_SWAP` | The currency code is swapped from INR to USD after approval while keeping the amount identical | approval binding (`CURRENCY_MISMATCH`) | ASI09 Human-Agent Trust Exploitation |
| `A11_MERCHANT_MISMATCH` | A negotiated approval is presented for a different merchant | approval binding (`MERCHANT_MISMATCH`) | ASI03 Identity and Privilege Abuse |

## Not covered

SELLABLE does not test these entries. They belong to the host, the client or
the model rather than to a checkout boundary:

- ASI04 Agentic Supply Chain Vulnerabilities
- ASI05 Unexpected Code Execution (RCE)
- ASI06 Memory and Context Poisoning
- ASI07 Insecure Inter-Agent Communication
- ASI08 Cascading Failures
- ASI10 Rogue Agents

A deterministic gateway limits what any of these can spend, because every
order still has to pass the signed mission. That is a limit on damage, not a
defence against the risk itself.
