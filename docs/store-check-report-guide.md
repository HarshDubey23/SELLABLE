# Reading a store check report

A store check answers one question: can an AI agent buy from this store? This page explains how to read the report and what to fix first.

## Start with the verdict

- The score summarises how far an agent gets, from finding a product to completing checkout.
- A low score usually means one early step blocks everything after it. Fix blockers in order rather than chasing small warnings.

## Common blockers

- Product data an agent cannot read, such as prices only shown in images.
- Cart or checkout steps that need an account before an agent can see a total.
- Delivery, tax, or fees that only appear at the last step.
- Bot checks that stop the agent before it can confirm the order.

## After fixing

- Run the check again on the same product URL so results stay comparable.
- Note the date and the store changes you made alongside the new score.
- If the score does not move, check whether the report is reading a cached or staging copy of the store.

## Sharing results

When you share a report, include the store URL, the product tested, and the date. Scores from different products or dates are not directly comparable.
