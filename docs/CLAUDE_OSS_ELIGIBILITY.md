# Claude for Open Source: eligibility notes

Checked on 15 December 2026 for the maintainer account `HarshDubey23` and this
repository. Sources: the program terms at
<https://www.anthropic.com/claude-for-oss-terms> and the program page at
<https://claude.com/contact-sales/claude-for-oss>, read from copies stored on
13 and 14 December 2026. Re-read both before applying, because terms change.

**Short answer: not yet.** The general requirements are met from
16 December 2026 at about 12:00 UTC (17:30 IST), when the GitHub account turns
two years old. None of the measurable qualifying routes is met today. The
nearest one is 20 outside contributors with merged pull requests into
SELLABLE: there are 9.

## The program

Approved maintainers get six months of Claude Ultra, as the terms put it. To qualify, the applicant must meet every general requirement and at
least one route.

## General requirements

| Requirement | Status | Evidence |
|---|---|---|
| A natural person, 18 or older | For Harsh to confirm | |
| GitHub account at least 2 years old | **Met from 16 Dec 2026, about 12:00 UTC** | GitHub user search places the account's creation on 16 Dec 2024 between 06:00 and 12:00 UTC. The earliest commit is also 16 Dec 2024. |
| Public GitHub activity in the last 90 days | Met | Commits to this repository on 13 Dec 2026 |
| Maintains a project under an OSI-approved licence | Met | SELLABLE is MIT licensed |
| Not affiliated with Anthropic | For Harsh to confirm | |

Do not apply before the account is two years old.

## Qualifying routes

| Route | Threshold | SELLABLE / Harsh today | Status |
|---|---|---|---|
| Dependent repositories | 500 | 0 found | Not met |
| Dependent packages | 100 | 0 found | Not met |
| Monthly downloads | 200,000 | Unknown; `sellable-mcp` has been on PyPI since 13 Dec 2026 | Almost certainly not met |
| Maintainer role at an open-source foundation | A recognised role | None known | Not met |
| Merged PRs into other people's repositories, last 12 months | 100 | 16 | Not met |
| Unique outside contributors with merged PRs into one repository, last 12 months | 20 | 9 | Not met |
| OpenSSF criticality score | 0.4 or higher | About 0.28 (estimate) | Not met |
| Ecosystem Impact (reviewed case by case) | Discretionary | See below | Open, but weak today |

Details behind the numbers:

- **Dependents.** GitHub code search outside this repository finds SELLABLE
  only in package-directory sites that list PyPI projects, not in projects that
  use it. deps.dev and pypistats.org could not be reached from here, so
  download counts and deps.dev dependents are unverified.
- **External merged PRs, 16:** mesa/mesa (3), graphistry/pygraphistry (5),
  NAMAN-VERMA-02/tokentax (3), NAMAN-VERMA-02/setu (1) and
  Gauravkkaushal/Browser-s-Agent (4). The program may not count every one: some
  are in small personal repositories. A further 15 PRs to other repositories
  are open, including the listing request on punkpeye/awesome-mcp-servers.
- **Outside contributors to SELLABLE, 9:** ZYZ666-RGB and frozenxnx (merged
  3 Nov 2026), NAMAN-VERMA-02 and Tanya-kiet (12 Nov), Chandan-yad,
  HarshitSaini111 and mikeyerke (12 Dec), flaviomartil and veeda241 (13 Dec).
  All of them stay inside the 12-month window until November 2027 at the
  earliest.
- **Criticality score.** See [CRITICALITY_SCORE_AUDIT.md](CRITICALITY_SCORE_AUDIT.md).

## The most achievable route

**20 unique outside contributors with merged PRs to SELLABLE.** It needs 11
more people. It is the route most directly in the maintainer's hands, and the
work that earns it is the same work that makes the project better: 39 scoped
issues are written up and ready to publish, contribution is now documented
for every platform, and review is promised within about three days. At the
pace of the last six weeks (9 contributors), it is realistic within the next
few months, but it depends on real people choosing to contribute.

The criticality route (0.4) moves mostly with outside mentions and
contributors from more organisations, so it follows the contributor route
rather than leading it.

The routes that must not be chased with shortcuts: splitting work into many
tiny PRs, opening throwaway PRs to other repositories, or asking friends to
make token contributions. These would misrepresent the project and are exactly
what a reviewer looks for.

## When to apply

1. Not before 16 Dec 2026, 12:00 UTC.
2. Preferably once one quantitative route is met (most likely the 20
   contributors).
3. Earlier only through the Ecosystem Impact track, with the honest framing
   below. It is discretionary, and SELLABLE's reach today is small (3 stars,
   9 forks), so a rejection is the likely outcome. I did not find whether a
   rejected applicant may apply again later; check that before applying early.

## Application draft

The form at <https://claude.com/open-source-max> asks for a GitHub sign-in, an
email address, how Claude would be used, and up to 500 words. The draft below
is about 330 words. Every number in it should be checked again on the day it
is sent.

> I maintain SELLABLE (https://github.com/HarshDubey23/SELLABLE), an MIT-licensed
> spending gateway for AI agents that shop. An agent can search a catalog and
> propose a basket, but it never sees amounts or payees: a deterministic
> gateway checks every proposal against a mission the human signed (budget,
> categories, expiry), issues a single-use approval bound to that exact basket,
> and writes a hash-chained audit log. It ships as an MCP server on PyPI
> (`sellable-mcp`) and in the official MCP Registry, with a Python client, a
> TypeScript client, examples for the Anthropic Messages API, LangChain and
> LlamaIndex, and adapters for CrewAI and the OpenAI Agents SDK. The test suite has about 750
> tests and runs on Linux and Windows.
>
> The project is young. The first commit was in August 2026 and the first PyPI
> release on 13 December 2026. It has 3 stars and 9 forks. Since November, 9
> people outside my account have had pull requests merged, mostly fixing
> validation and adding examples.
>
> I am applying under [the route that is met on the day, or "Ecosystem Impact"].
> [If Ecosystem Impact:] I don't yet meet the quantitative thresholds. My case
> is that the problem SELLABLE works on, keeping agent payments inside limits a
> person set, will matter to anyone building agentic commerce, and an open,
> testable reference for it is useful now, before closed ones become the default.
>
> How I would use Claude:
> - Reviewing outside pull requests faster and more carefully, especially
>   changes to the gateway rules, where a missed edge case costs money.
> - Keeping protocol support current as the MCP specification changes, and
>   testing against more MCP clients.
> - Turning issue reports into well-scoped "good first issues" so new
>   contributors can start without help.
> - Writing property-based tests for the budget and audit invariants.
>
> Over the next six months I plan to publish the issue backlog, add LangGraph
> and human-review examples, and reach a 3.0 release with a stable client API.

Notes for whoever sends it:

- Leave out anything that is not true on the day, and do not round up.
- Name only routes that are actually met. If none is, use Ecosystem Impact.
- The usage section is the strongest part; keep it specific.
- The Messages API example is on the `examples/anthropic-messages-tools`
  branch. Mention it only once it is merged.
