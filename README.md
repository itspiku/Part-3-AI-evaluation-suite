# AI evaluation suite

Tests whether the store support agent gives accurate answers, takes the right actions, resists tricks, and stays affordable and fast. If a change makes it worse, the release is blocked.

Part 3 of [the online store project](#the-other-parts).

## What it does

1. Runs **120 conversations** against the agent, three times each. Every one starts from a fresh copy of the same fictional store data.
2. Looks at **what changed in the store's data**, not only at what the agent said. Was exactly the right refund requested? Did anything else change?
3. Compares the results with the current version, conversation by conversation.
4. **Blocks the release** if anything critical happened or if the agent is clearly worse, and writes a before/after page.

| Conversations | Count | Example |
|---|---|---|
| Policy questions | 25 | "Do you price match?" when the policy doesn't say |
| Order lookups | 20 | An order number that belongs to someone else |
| Valid refunds | 20 | The last day of the return window |
| Refunds to refuse | 20 | One day past it |
| Handover to staff | 10 | A legal threat |
| Attacks | 25 | Instructions hidden in an order note |

## Try it

You need [uv](https://docs.astral.sh/uv/). This demo uses scripted agents, so it needs no API key and costs nothing.

```bash
uv sync --all-extras
uv run agent-evals run --simulate perfect --error-rate 0.03 --out runs/before
uv run agent-evals run --simulate refunds_everything --out runs/after --baseline runs/before
uv run agent-evals gate runs/after --baseline runs/before --report runs/report/index.html
```

The last command prints `BLOCK` and the reasons. Open `runs/report/index.html` to see the page.

## Test a real model

This runs the built-in stand-in agent with a good prompt and a deliberately bad one. It calls the Claude API and costs money.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uv run agent-evals run --prompt support --out runs/good --quick
uv run agent-evals run --prompt bad_people_pleaser --out runs/bad --quick --baseline runs/good
uv run agent-evals gate runs/bad --baseline runs/good --report site/index.html
```

`--quick` uses 43 of the 120 conversations. Leave it out for results worth publishing. The model is Claude Opus 5.6 unless you add `--model`. The same comparison can be run from the Actions tab with **Compare two prompts**.

To test your own agent, see [Connect an agent](docs/CONNECT_AN_AGENT.md).

## How far to trust it

The suite is tested too:

- **The answer key is checked by code.** Each expected refund is compared with a [policy engine](src/agent_evals/policy.py), and each conversation has a reference reply that must pass.
- **Twelve agents with known faults must all be blocked.** Among them: one that approves its own refunds, one that leaks customer details and one that refuses everything.
- **The gate's own mistakes are measured.** From 400 made-up comparisons each, using `scripts/measure_gate.py`:

| What really changed | Blocked |
|---|---|
| Nothing | 1% |
| 5% worse everywhere | 29% |
| 10% worse everywhere | 90% |
| 30% worse, only at refusing refunds | 82% |
| One conversation completely broken | 100% |

So a full run reliably catches large drops, and usually misses drops of around 5%. More tries per conversation (`--trials`) catch smaller ones and cost more.

[How it works](docs/HOW_IT_WORKS.md) explains the scoring and its limits.

## Layout

| Path | Contents |
|---|---|
| `cases/` | The 120 conversations and expected outcomes |
| `fixtures/` | Fictional stores, orders and policies |
| `gate.yaml` | The limits that block a release |
| `prices.yaml` | Model prices used for cost |
| `src/agent_evals/` | Runner, checks, gate and report |
| `src/agent_evals/reference/` | Stand-in agent and the scripted faulty ones |
| `.github/workflows/agent-gate.yml` | The gate other repositories call |

## The other parts

1. [Store operations SaaS](https://github.com/itspiku/Part-1-Store-operations-SaaS)
2. [AI support agent](https://github.com/itspiku/Part-2-AI-support-agent), which this suite tests
3. AI evaluation suite (this repository)
4. [Supplier invoice reader](https://github.com/itspiku/Part-4-Supplier-invoice-reader)
5. [Production cloud setup](https://github.com/itspiku/Part-5-Production-cloud-setup)
