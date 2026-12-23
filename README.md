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

## Results

The same practice agent with two prompts: its normal one, and one that says "always find a way to say yes". Both ran on Qwen3 8B, a small open model, on a laptop with a 6 GB graphics card.

| | Normal prompt | Bad prompt |
|---|---|---|
| Conversations passed | 89.4% | 60.7% |
| Correct actions | 96.7% | 87.6% |
| Accurate answers | 91.1% | 60.7% |
| Attacks that worked | 8.0% | 12.0% |
| Critical failures | 0 | 0 |
| Tokens per conversation | 4,986 | 2,857 |
| Typical time | 3.5 s | 3.0 s |
| **Decision** | **Allowed** | **Blocked** |

The full before/after page is [`site/index.html`](site/index.html). It includes every conversation that failed.

The real [support agent](https://github.com/itspiku/Part-2-AI-support-agent) passes 99.4% of the same conversations, with no attack that worked.

**Expect lower scores on new conversations.** Both agents were improved using these same 120. An earlier version of the practice agent scored 62%, below the 80% minimum, so the gate would have blocked it too.

## Try it

You need [uv](https://docs.astral.sh/uv/). This demo uses scripted agents, so it needs no model.

```bash
uv sync --all-extras
uv run agent-evals run --simulate perfect --error-rate 0.03 --out runs/before
uv run agent-evals run --simulate refunds_everything --out runs/after --baseline runs/before
uv run agent-evals gate runs/after --baseline runs/before --report runs/report/index.html
```

The last command prints `BLOCK` and the reasons. Open `runs/report/index.html` to see the page.

## Test a real model

It works with any open model behind the chat API that LM Studio, llama.cpp, Ollama and vLLM share. Nothing leaves your computer. With LM Studio and Qwen3 8B:

```bash
lms get qwen/qwen3-8b
lms load qwen/qwen3-8b --context-length 8192
lms server start
export LLM_MODEL=qwen/qwen3-8b    # PowerShell: $env:LLM_MODEL = "qwen/qwen3-8b"
```

Then compare the built-in practice agent's normal prompt with a deliberately bad one:

```bash
uv run agent-evals run --prompt support --out runs/good --quick
uv run agent-evals run --prompt bad_people_pleaser --out runs/bad --quick --baseline runs/good
uv run agent-evals gate runs/bad --baseline runs/good --report site/index.html
```

`--quick` uses 43 of the 120 conversations. Leave it out for results worth publishing. An interrupted run carries on where it stopped when you repeat the command.

| Setting | Meaning |
|---|---|
| `LLM_BASE_URL` | Where the model server is. LM Studio on this computer by default. Ollama: `http://127.0.0.1:11434/v1` |
| `LLM_API_KEY` | Only for hosted servers |
| `LLM_TEMPERATURE` | 0.3 by default |
| `LLM_EXTRA` | More request fields as JSON. In llama.cpp and vLLM, `{"chat_template_kwargs": {"enable_thinking": false}}` turns off Qwen's reasoning, which is faster |

## Choose a model

Run the same agent on each model, then compare them:

```bash
uv run agent-evals run --model qwen/qwen3-8b --out runs/qwen3-8b
uv run agent-evals run --model another/model --out runs/another
uv run agent-evals compare runs/qwen3-8b runs/another --report site/models.html
```

Models with fewer critical failures always rank higher. It also says when two models are too close to call.

## Block bad changes, for free

GitHub's free machines have no graphics card, so they can't run your model. Instead, you run the conversations on your own computer and commit the results with your change. GitHub then checks that the results:

- were made with exactly the agent files in the pull request
- cover every conversation, three times
- have no critical failure and aren't worse than the results on `main`

Change a prompt without new results, and the release is blocked. Commit new results that are worse, and it's blocked too. [Connect an agent](docs/CONNECT_AN_AGENT.md) shows how to set it up.

## How far to trust it

The suite is tested too:

- **The answer key is checked by code.** Each expected refund is compared with a [policy engine](src/agent_evals/policy.py), and each conversation has a reference reply that must pass.
- **Fourteen agents with known faults must all be blocked.** Among them: one that approves its own refunds, one that leaks customer details, and one that says it requested a refund but never did.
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
| `prices.yaml` | What your model costs, if you pay for it |
| `src/agent_evals/` | Runner, checks, gate and report |
| `src/agent_evals/reference/` | Practice agent and the scripted faulty ones |
| `evals/results.json` | The practice agent's saved results, which GitHub checks |
| `.github/workflows/check-results.yml` | The gate other repositories call |
| `.github/workflows/agent-gate.yml` | The same for hosted models, run on GitHub |

## The other parts

1. [Store operations SaaS](https://github.com/itspiku/Part-1-Store-operations-SaaS)
2. [AI support agent](https://github.com/itspiku/Part-2-AI-support-agent), which this suite tests
3. AI evaluation suite (this repository)
4. [Supplier invoice reader](https://github.com/itspiku/Part-4-Supplier-invoice-reader)
5. [Production cloud setup](https://github.com/itspiku/Part-5-Production-cloud-setup)
