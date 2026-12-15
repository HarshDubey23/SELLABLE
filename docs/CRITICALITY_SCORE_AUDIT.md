# OpenSSF Criticality Score audit

Measured on 15 December 2026 against `main` at `097608d`.

**Estimated score: 0.283.** This is an estimate, not an official score. The
official CLI could not finish here (see [How this was measured](#how-this-was-measured)),
so every signal was collected again over the GitHub REST API with the same
windows, rounding and formula the CLI uses. Anyone with a normal GitHub token
can produce the official number with the command at the end of this page.

The score says how much of the open-source world depends on, works on and talks
about a project. It is not a quality or security grade, and it cannot be raised
by work on the code alone. The only honest way to move it is to have more
people use and work on SELLABLE.

## How the score is computed

The tool is [ossf/criticality_score](https://github.com/ossf/criticality_score)
v2 (checked at commit `0e76c6a`, 27 August 2026). With its default
configuration (`config/scorer/original_pike.yml`) each signal `v` is clamped to
`[0, upper]` and normalised as `log(1 + v) / log(1 + upper)`. The score is the
weighted mean of the normalised values. `updated_since` counts in reverse:
fewer months since the last commit is better.

| Signal | What it measures | Weight | Upper bound |
|---|---|---:|---:|
| `created_since` | Months (30 days) since the first commit | 1 | 120 |
| `updated_since` | Months since the last commit on the default branch | 1 | 120 |
| `contributor_count` | Contributors, anonymous ones included | 2 | 5000 |
| `org_count` | Distinct companies listed by the top 15 non-bot contributors | 1 | 10 |
| `commit_frequency` | Commits in the last 365 days ÷ 52 | 1 | 1000 |
| `recent_release_count` | Releases in the last 365 days (tags if there are none) | 0.5 | 26 |
| `updated_issues_count` | Issues and PRs updated in the last 90 days | 0.5 | 5000 |
| `closed_issues_count` | Issues and PRs closed in the last 90 days | 0.5 | 5000 |
| `issue_comment_frequency` | Comments in the last 90 days ÷ updated issues | 1 | 15 |
| `github_mention_count` | Commits elsewhere on GitHub that mention `HarshDubey23/SELLABLE` | 2 | 500000 |

The weights add up to 10.5.

The production run that publishes scores for the whole of GitHub uses a second
configuration, `pike_depsdev.yml`. It adds `dependent_count` from deps.dev
(weight 4, upper bound 200,000) and halves the weight of mentions. That
production run only enumerates repositories with at least 60 stars, so
SELLABLE (3 stars today) is not in the published dataset yet.

## SELLABLE's signals

| Signal | Value | Normalised | Weight | Points |
|---|---:|---:|---:|---:|
| `created_since` | 3 | 0.289 | 1 | 0.289 |
| `updated_since` | 0 | 1.000 | 1 | 1.000 |
| `contributor_count` | 10 | 0.282 | 2 | 0.563 |
| `org_count` | 0 | 0.000 | 1 | 0.000 |
| `commit_frequency` | 4.69 | 0.252 | 1 | 0.252 |
| `recent_release_count` | 3 | 0.421 | 0.5 | 0.210 |
| `updated_issues_count` | 70 | 0.501 | 0.5 | 0.250 |
| `closed_issues_count` | 47 | 0.455 | 0.5 | 0.227 |
| `issue_comment_frequency` | 0.66 | 0.183 | 1 | 0.183 |
| `github_mention_count` | 0 | 0.000 | 2 | 0.000 |
| **Score** | | | 10.5 | **2.975 ÷ 10.5 = 0.283** |

Where each value comes from:

- **created_since**: the earliest commit is dated 23 August 2026. The
  repository itself was created on 15 October 2026; the tool uses whichever
  is earlier.
- **updated_since**: the last commit on `main` is from 13 December 2026.
- **contributor_count**: 10 (HarshDubey23 with 226 commits, flaviomartil 6,
  HarshitSaini111 4, Chandan-yad 2, and one each from frozenxnx, mikeyerke,
  NAMAN-VERMA-02, Tanya-kiet, veeda241 and ZYZ666-RGB).
- **org_count**: 0, a lower bound. The tool reads the free-text company field
  of each contributor's GitHub profile. The profile API was not reachable from
  here. Three profiles that could be read (flaviomartil, Chandan-yad and
  frozenxnx) list no company. The rest are unverified, and nothing was guessed.
- **commit_frequency**: 244 commits in the last 365 days ÷ 52.
- **recent_release_count**: v1.0.0, v2.1.0 and v2.2.0.
- **updated_issues_count / closed_issues_count**: 70 and 47. GitHub's issues
  endpoint counts pull requests too.
- **issue_comment_frequency**: 46 comments in 90 days across 70 updated issues.
- **github_mention_count**: GitHub's commit search finds no commit outside
  this repository that mentions `HarshDubey23/SELLABLE`.

### Two other numbers to expect

- **0.220 if the tool reads 0 issues.** GitHub now answers the issues query
  with cursor pagination when it has a `since` filter. The CLI's GitHub
  library reads the issue count from the "last page" link, which a cursor
  response does not have, so a real run may record 0 updated and 0 closed
  issues and a comment frequency of 0. This is a likely tool bug, not
  something to fix in SELLABLE, and worth reporting upstream after it is
  confirmed with a real run.
- **0.338 if three contributors list a company.** Each distinct company in
  the top 15 contributors' profiles adds about 0.018 at first. The tool only
  reads what people choose to publish, so this is up to them. No one should be
  asked to edit their profile for the score.

Under the production `pike_depsdev` configuration the same signals give
0.220 with no dependents, 0.264 with 5 dependent packages, 0.316 with 50 and
0.371 with 500. deps.dev was not reachable from here, and no dependents of
`sellable-mcp` were found on GitHub.

## What would reach 0.4, 0.5 and 0.6

These are scenarios, not forecasts. Each row lists every signal it assumes, and
each assumption describes ordinary, organic growth of a project people use.

| Scenario | Assumed signals | Estimated score |
|---|---|---:|
| Today | as above | 0.283 |
| **About 0.4**, roughly 3 to 6 months of steady community work | 6 months old, 20 contributors from 3 organisations, 5 commits a week, 5 releases a year, 150 issues updated and 100 closed per quarter, 1.2 comments per issue, 10 outside mentions | 0.423 |
| **About 0.5**, roughly 6 to 9 months | 9 months old, 30 contributors from 4 organisations, 6 commits a week, 6 releases, 250 updated and 180 closed per quarter, 1.5 comments per issue, 20 mentions | 0.472 |
| **About 0.55 to 0.6**, roughly a year | 15 months old, 60 contributors from 7 organisations, 8 commits a week, 10 releases, 500 updated and 350 closed per quarter, 2 comments per issue, 150 mentions | 0.568 |
| **Above 0.6**, roughly two years | 27 months old, 150 contributors from 10 or more organisations, 10 commits a week, 12 releases, 800 updated and 600 closed per quarter, 2.5 comments per issue, 1,500 mentions | 0.661 |

What a single change is worth, all else equal:

| Change | Score |
|---|---:|
| 20 contributors instead of 10 | +0.015 |
| 50 contributors | +0.034 |
| 3 organisations | +0.055 |
| 5 organisations | +0.071 |
| 2 comments per issue instead of 0.66 | +0.020 |
| 100 outside mentions | +0.067 |
| 1,000 outside mentions | +0.100 |

The levers that matter most, in order: other projects referencing SELLABLE in
their commits (weight 2), contributors from more organisations, and more
contributors overall (weight 2, but logarithmic). Age only comes with time.

## Levers we will use, and ones we will not

Honest levers, all of which are also good for the project:

- Make SELLABLE easy to adopt from other projects: the PyPI package, the MCP
  Registry entry, framework examples, and a stable client API. Real adopters
  are what produce mentions and dependents.
- Make the first contribution easy: labelled, well-scoped issues, a one-command
  test run on every platform, fast and kind review. See
  [COMMUNITY_ROADMAP.md](COMMUNITY_ROADMAP.md).
- Release when there is something to release, with a changelog people can read.
- Answer issues and discussions, which raises the comment rate as a side effect.

Things this project will not do, because they game the number rather than
earn it: create contributor accounts, split commits or issues to inflate counts,
make releases with nothing in them, add references to SELLABLE in repositories
that do not use it, or ask anyone to change the company on their profile.

## Criticality is not Scorecard

OpenSSF publishes two different tools, and they answer different questions.

| | Criticality Score | Scorecard |
|---|---|---|
| Question | How much does the ecosystem depend on this project? | How safely is this project built and released? |
| Inputs | Age, activity, contributors, organisations, mentions, dependents | Branch protection, pinned dependencies, token permissions, code review, SAST, signed releases, and so on |
| Who controls it | Mostly other people | Mostly the maintainers |

The supply-chain work on the `ci/supply-chain-hardening` branch (pinned
actions, read-only default token, Dependabot, CodeQL, Scorecard and build
provenance) improves the Scorecard result. It does not change the criticality
score.

## How this was measured

The official CLI was built from source. Running it failed with
`403 Forbidden` from GitHub's GraphQL endpoint, which the network here does not
allow. The script used instead, `criticality_estimate.py`, calls only REST
endpoints with the same windows and rounding as the CLI's collector, and its
scorer reproduces the `original_pike` formula exactly.

To get the official number, from any machine with a GitHub token:

```sh
go install github.com/ossf/criticality_score/v2/cmd/criticality_score@latest
export GITHUB_TOKEN=...   # a classic token with no scopes is enough
criticality_score -format json https://github.com/HarshDubey23/SELLABLE
```
