## What and why

<!-- One or two sentences. Link the issue: Fixes #123 -->

## How it was tested

<!-- Commands you ran and what they showed. `make ci` covers what CI runs. -->

## Checklist

- [ ] `make ci` passes locally
- [ ] New behaviour has a test (for money-path changes, the refusal path too)
- [ ] No AGENTS.md invariant is weakened (gateway purity, no model-fillable money fields, one door to payments, single-use bound approvals)
- [ ] `docs/generated/truth.json` and the README counts are not in this PR (the maintainer regenerates them on `main` before each release)
- [ ] For user-visible changes, a one-line CHANGELOG entry is in the section below (the maintainer adds it to CHANGELOG.md with your handle when merging, so PRs don't conflict there)

## CHANGELOG entry

<!-- One line, or "none". -->

## AI assistance

<!-- "None", or which tool you used, which parts it wrote and how you checked them. -->

## How did you find SELLABLE?

<!-- Optional: a program (SWoC etc.), a listing site, a post, a friend. It helps us know where to look for contributors. -->
