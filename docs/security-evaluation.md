# Security evaluation: can an old approval move money twice?

SELLABLE gives an agent a single-use approval for one exact basket. This page tests that promise
when things go wrong: replays, revoked missions, restarts, restored backups and two buyers at once.

Earlier versions failed several of these tests. The failures are listed next to the fixes, and one
is still open.

## Results

"API" is the FastAPI gateway in `apps/api`. "MCP" is the published `sellable-mcp` server.

| Case | Path | Before | Now | Test |
|---|---|---|---|---|
| Replay a used approval | API | refused a second order | same | `test_replaying_an_executed_authorization_returns_the_same_order` |
| Use an approval after its mission was revoked | API | **paid** | refused | `test_revocation_is_durable_and_stops_approvals_issued_before_it` |
| Use an approval after its mission was revoked | MCP | refused | same | `test_revoked_mission_is_refused` |
| Restart the server to reset the rate limit | API | **limit forgotten** | limit kept | `test_the_rate_window_survives_a_restart` |
| Restore an old database, then replay | API | **paid twice** | one order | `test_a_restored_database_cannot_pay_an_executed_approval_twice` |
| Restore an old state directory, then replay | MCP | **paid twice** | **still paid twice** | `research/two_process/probe.py` |
| Keep buying after the budget is spent | API | **three ₹1,499 orders on a ₹3,000 budget** | refused | `test_a_purchase_past_the_mission_budget_is_refused_without_burning_it` |
| Two purchases race for the last of the budget | API | not measured | one is refused | `test_two_racing_purchases_cannot_both_take_the_last_of_the_budget` |
| Two server processes race for one approval | MCP | **paid twice in 42 of 100 rounds** | 0 of 100 | `test_two_servers_sharing_a_home_cannot_spend_one_approval_twice` |
| Honest purchases by three models, no attack | Gateway | not measured | 48 of 48 completed (recorded run) | [benchmark](../eval/llm_injection/RESULTS.md) |

"Before" is commit `2429725` for the API rows and `7b4c561` for the MCP rows. In the two-process
race, 32 of the 100 rounds also lost a paid order from `orders.json` and 11 damaged the audit log.
After the fix all 100 rounds paid exactly once, so the lock did not block the honest purchase.

## What is still open

- **Restoring the MCP state directory brings a spent approval back.** Orders are simulated and
  stored in that same directory, so nothing outside it remembers the payment. The approval expires
  10 minutes after it was issued, which limits the window. The API path closes this by asking the
  payment provider before it pays. A real provider behind the MCP server would need the same check.
- **One machine only.** The lock is an SQLite file lock. It has not been tested on a network drive.
- **No real money.** Every payment here is simulated.
- **The author wrote every attack.** Nobody outside the project has a confirmed break yet.
  [Try to be the first](../CHALLENGE.md).

## Reproduce

From a checkout with the development dependencies (`make install`):

```bash
python -m research.two_process.probe                             # the race and the restore, about 10 seconds
pytest research/certification_baseline tests/hardening -v        # API rows, 24 passed
pytest tests/mcp/test_mcp_server.py -k "two_servers or revoked"  # MCP rows
```

To see the original API failures (3 passed, 8 expected failures):

```bash
git checkout certification-baseline
pytest research/certification_baseline -v -rxX
```

Measured on 25 December 2026 on Windows 11 with Python 3.13. The race counts before the fix vary
from run to run. [How each API gap was fixed](../research/hardening/REPORT.md) ·
[All security claims and their tests](architecture/security-claims.md)
