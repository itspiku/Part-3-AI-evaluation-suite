# Connect an agent

## 1. Add the endpoints

Provide the five endpoints in [the contract](CONTRACT.md), turned on only when `EVAL_MODE=1`. Then check them:

```bash
uv run agent-evals run --target http://127.0.0.1:8100 --quick --trials 1 --out runs/first
```

To work on one kind of failure, run it as normal tests:

```bash
EVAL_TARGET_URL=http://127.0.0.1:8100 uv run pytest tests/test_live.py -n 0 -k refund
```

## 2. Add the gate to the agent's repository

Create `.github/workflows/evals.yml` there. The `setup` and `start` commands below are placeholders for your own:

```yaml
name: Evals
on:
  pull_request:
permissions:
  contents: read
jobs:
  agent:
    uses: itspiku/Part-3-AI-evaluation-suite/.github/workflows/agent-gate.yml@main
    with:
      setup: uv sync --locked
      start: uv run uvicorn support_agent.main:app --port 8100
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

Then, in that repository's settings:

1. Add `ANTHROPIC_API_KEY` under **Secrets and variables > Actions**.
2. Under **Rules > Rulesets**, protect `main`, require a pull request, and require the check named **agent / gate**. Until you do this, a red result is only a warning. GitHub's free plan offers rulesets on public repositories.

To save money, add `quick: true` for everyday pull requests and run the full set before a release.

This repository must be public, or shared with the other one, so that the workflow can be used. For stability, replace `@main` with a commit SHA and set `suite_ref` to the same one.

## 3. Save a baseline

Without a baseline, only the fixed limits apply. After the first good run, download the `agent-gate` artifact, copy its `baseline.json` to `evals/baseline.json` in the agent's repository, and merge it.

The gate always reads the baseline from the target branch, so a pull request can't lower its own bar. Update it when a better version is released, or when the suite says the baseline is out of date.

## 4. Prove it

Open a pull request that changes the prompt to always agree to refunds. The check should go red and the merge button should be disabled. Keep that pull request: it's the best evidence that this works.

## 5. Publish the results

Save a report as `site/index.html` in this repository. The **Publish results** workflow puts it on GitHub Pages, once Pages is turned on with **GitHub Actions** as its source.
