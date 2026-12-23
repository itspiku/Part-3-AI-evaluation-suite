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

## 2. Save the first results

Start the agent, then run every conversation from this repository. `--files` lists everything that can change the agent's behaviour: code, prompts and settings. The results are tied to those files.

```bash
uv run agent-evals run --target http://127.0.0.1:8100 --out runs/new --root ../Part-2-AI-support-agent --files src/support_agent
uv run agent-evals save runs/new --out ../Part-2-AI-support-agent/evals/results.json
```

Commit `evals/results.json` to the agent's `main` branch. Those are now the results to beat.

Restart the agent after every change and before every run. The suite can see your files, but not whether the running agent has loaded them.

## 3. Add the gate to the agent's repository

Create `.github/workflows/evals.yml` there:

```yaml
name: Evals
on:
  pull_request:
permissions:
  contents: read
jobs:
  agent:
    uses: itspiku/Part-3-AI-evaluation-suite/.github/workflows/check-results.yml@main
    with:
      files: src/support_agent
```

Then open that repository's settings, and under **Rules > Rulesets** protect `main`, require a pull request, and require the check named **agent / gate**. Until you do this, a red result is only a warning. GitHub's free plan offers rulesets on public repositories.

This repository must be public, or shared with the other one, so that the workflow can be used. For stability, replace `@main` with a commit SHA and set `suite_ref` to the same one. Otherwise a new version of the suite can make saved results out of date.

## 4. Change the agent

1. Edit the prompt, code or model on a branch, and restart the agent.
2. Run the suite again, adding `--baseline ../Part-2-AI-support-agent/evals/results.json` and a new `--out` folder. New failures get extra tries.
3. Save over `evals/results.json` and commit it together with the change.

The check compares it with the results on `main`. When the pull request is merged, its results become the ones to beat.

**Prove it once:** open a pull request that tells the agent to always agree to refunds. It should be blocked both before and after you commit its results. Keep that pull request as evidence.

If your model can't reach the default limits yet, copy [`gate.yaml`](../gate.yaml) to the agent's repository, lower `min_pass_rate`, and set `rules: evals/gate.yaml`. The rules are always read from `main`, so a pull request can't loosen them for itself.

## If the model is hosted

GitHub can then run the conversations itself. Use `agent-gate.yml` in place of `check-results.yml`. Its `setup` and `start` inputs are the commands that install and start your agent, and the secret `LLM_API_KEY` is passed to it. It compares with `evals/results.json` on `main` in the same way.

## 5. Publish the results

Save a report as `site/index.html` in this repository. The **Publish results** workflow puts it on GitHub Pages, once Pages is turned on with **GitHub Actions** as its source.
