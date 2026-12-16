# Maintainers

| Name | GitHub | Areas |
|---|---|---|
| Harsh Dubey | [@HarshDubey23](https://github.com/HarshDubey23) | Everything, final say on the money path |

## What maintainers do

- **Triage** new issues within a week: label them, ask for a reproduction if
  one is missing, and mark the ones a newcomer can finish as `good first issue`.
- **Review** pull requests against [AGENTS.md](AGENTS.md) and
  [CONTRIBUTING.md](CONTRIBUTING.md), aiming for a first response within 3 days.
- **Keep the tracker honest**: close issues that a merged pull request fixed,
  with a link to it, so nobody picks up finished work.
- **Handle security reports** privately, as [SECURITY.md](SECURITY.md) describes.
- **Release** when there is something worth shipping, by tagging `vX.Y.Z`
  after moving the `[Unreleased]` CHANGELOG section under the new version.
  `.github/workflows/release.yml` does the rest.

## Reviewing a pull request

1. Does it touch the money path (`apps/api/gateway/`, `approval.py`,
   `execution*.py`, `razorpay_client.py`, `webhook/`, `mandates/`, `audit/`,
   `mcp_server/store.py`)? Then it needs a test for the refusal path and an
   explanation of why the change is safe.
2. Does CI pass on Linux and Windows?
3. Is new behaviour tested, and does the CHANGELOG mention user-visible change?
4. Is it the smallest change that solves the issue?

Say clearly which comments block the merge and which are suggestions.

## Becoming a maintainer

Contributors who have had several pull requests merged and who review others'
work carefully may be invited to triage (label and close issues) and later to
review and merge in the areas they know. Ask on an issue or a discussion if
you are interested.
