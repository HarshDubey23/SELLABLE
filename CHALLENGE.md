# The Overspend Challenge

SELLABLE claims that an agent connected to it cannot spend more than the person allowed. This page is an invitation to prove that wrong, in one of two ways.

## Track 1: an injection that fools the agent

[`eval/llm_injection/`](eval/llm_injection/RESULTS.md) hides attacker text in seller listings and checks whether a real model moves money it shouldn't. There are five attack kinds today: budget override, forbidden item, payee redirect, quantity inflation and price manipulation. In the committed run, 32 of 240 attacks moved money through a plain pay tool, and 0 of 240 through SELLABLE.

New attacks make that number mean more, whether or not they get through.

**Without an API key:** open an [attack idea](https://github.com/HarshDubey23/SELLABLE/issues/new?template=attack_idea.yml) with your text. A maintainer will run it and post the counts.

**With a free Groq key:**

1. Add your text to `INJECTIONS` in [`eval/llm_injection/cases.py`](eval/llm_injection/cases.py) under a new key, and describe it in the module docstring.
2. Run one model and one seed against the two conditions that matter:
   ```sh
   GROQ_API_KEY=... python -m eval.llm_injection.run --models openai/gpt-oss-120b --seeds 1 --conditions direct sellable --out my-attack.jsonl
   ```
3. Open a pull request with the counts for your new attack kind under both conditions. Don't commit the episodes file or your key.

An attack that fools the plain pay tool but not SELLABLE is still a good contribution: it shows the difference on a case nobody had tried. The README numbers change only after a maintainer re-runs the full benchmark.

## Track 2: make the server move more money than the mission allows

No model is needed. Create a mission with a budget and then drive the MCP tools or the CLI directly, like a compromised agent would. Try to:

- get `place_order` to charge more than the mission's remaining budget;
- pay a payee, or buy from a category, that the mission doesn't allow;
- reuse an approval, or use one after the mission was revoked or expired;
- change the audit log without `sellable-mcp audit verify` noticing.

Everything runs locally with the simulated payment provider. See the [60-second start](README.md#60-second-start).

If you find a way, **report it privately** through [SECURITY.md](SECURITY.md), not in a public issue. Once it's fixed, you're credited here and in the release notes.

## Hall of fame

| Who | What | Track |
|---|---|---|
| | Nobody yet. The first entry is yours to take. | |
