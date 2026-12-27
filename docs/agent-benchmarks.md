# Evaluate a shopping agent

[SELLABLE Checkout Bench](https://huggingface.co/datasets/Harsharhs/sellable-checkout-bench) provides synthetic checkout scenarios for policy classification and basket repair. Use it to compare model versions, prompts or frameworks before shipping a purchasing assistant.

## Quick start

```sh
python -m pip install huggingface_hub
hf download Harsharhs/sellable-checkout-bench --repo-type dataset --revision 70203cdd8a80bb17a9bb1b54a5a67f108a603c6a --local-dir checkout-bench
```

Read each line of `checkout-bench/data/policy-test.jsonl` (or `repair-test.jsonl`). Send only the `prompt` to your agent. Store one JSON object per line in `predictions.jsonl` with its case ID and parsed prediction. A policy prediction is a label string. A repair prediction is a list of SKU/quantity objects.

```sh
python checkout-bench/benchmark.py score --track policy --split test --predictions predictions.jsonl
```

For repair use `--track repair`. The scorer rejects missing, unknown and duplicate case IDs. It measures unsafe approvals, unnecessary rejections, feasibility and retained utility. An empty basket earns full utility only when no requested units can be retained. The published examples include references, so use validation for tuning and treat test results as public regression evidence.

## Reproduce the baseline

From a SELLABLE checkout, with its dependencies installed, run the benchmark verifier with the checkout root on the Python import path. For example in PowerShell:

```powershell
$env:PYTHONPATH = (Get-Location).Path
python checkout-bench/benchmark.py verify
```

This exercises the local replay API with synthetic data. It never places an order or moves money. The published results are deterministic baselines, not LLM scores. The dataset card describes the generation, limitations and contribution process.

When reporting results, specify the dataset revision, agent configuration, model, prompt and scorer output. Do not treat a policy prediction of PENDING as a payment authorization.
