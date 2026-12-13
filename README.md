# Book of Code

**You asked an AI to build software. Do you know what it built?** Book of Code reads the project and explains it back to you in plain language, so you can follow what your coding agent wrote without reading the code.

Read any codebase as a book. Point it at a project and it writes **a chapter per feature**, with each function's logic as **plain pseudocode** and an **advisory engineering grade** for each piece: *Under-engineered*, *Best-engineered* or *Over-engineered*, with the reason, a suggestion and recommendations.

- **Free first.** Without any AI it still reads every file, finds every function, measures it, links who calls whom, groups the code into features and writes a navigable book of exact facts.
- **AI on top, your choice, your key.** Use your own API key with Anthropic, OpenAI, **Kimi K2.6**, **DeepSeek V4 Pro**, Google, or any OpenAI-style service (OpenRouter, Together, a local server); or your own signed-in CLI (Claude Code); or any command-line tool. Switch with one flag. Keys are read from your environment and go only to the service you chose.
- **One folder out.** A static HTML book (opens from disk, no server) plus the same chapters as Markdown.
- **Live app, locally.** `bookofcode serve` opens a control panel: pick the AI and a spending cap, watch progress and cost, stop, re-grade one piece, ask a second provider.
- **Never touches the project it reads.** Cache and progress live in `~/.cache/bookofcode/`.

```
bookofcode scan .                      # what is here (free)
bookofcode book . --out book           # the book from the code alone (free)
bookofcode estimate . --provider claude-cli
bookofcode run . --provider anthropic --budget 10 --out book
bookofcode run . --provider deepseek --no-grade --out book   # readable pseudocode only, no grades (about a quarter of the cost)
bookofcode serve .                     # the live local app
bookofcode export . --out book         # rebuild the book from what is already generated, no AI
```

## Install

```
pipx install bookofcode                  # or: uvx bookofcode ...
pipx install "bookofcode[anthropic]"     # add an API provider: [anthropic] [google] [all]; OpenAI, Kimi and DeepSeek are included
```

Python 3.11 or newer. Nothing else: no Node, no compiler. The code readers ship as wheels.

## Choosing how the AI is reached

| Mode | How | Good for | Watch out for |
|---|---|---|---|
| `--provider claude-cli` | Uses the `claude` command you are already signed in to. No key. | No per-token bill, nothing to set up. | One request at a time or two, slower; subject to that service's limits and terms for bulk use. |
| `--provider anthropic` | `ANTHROPIC_API_KEY` | Fast, parallel. | Costs per token: run `estimate` first and set `--budget`. |
| `--provider openai` | `OPENAI_API_KEY` | OpenAI models. | Same. |
| `--provider kimi` | `MOONSHOT_API_KEY` (or `KIMI_API_KEY`). Default model `kimi-k2.6`. | An open-weights model at a low price. **Experimental: not yet verified against the live service.** | Keys are regional: a key from `platform.moonshot.cn` needs `MOONSHOT_BASE_URL=https://api.moonshot.cn/v1`. |
| `--provider deepseek` | `DEEPSEEK_API_KEY`. Default model `deepseek-v4-pro`. | Open-weights, low price. **Verified:** 6 of 6, twice, on the calibration set with `deepseek-v4-pro` (about $0.07 to $0.09 a run). | Same. |
| `--provider openai-compatible` | `OPENAI_API_KEY` + `OPENAI_BASE_URL`, and `--model` | OpenRouter, Together, Novita, a local server, any host of these models. | You choose the model name that host uses. |
| `--provider google` | `GEMINI_API_KEY` | Gemini models. | Same. |
| `--provider command` | `command = "your-tool"` in `bookofcode.toml`; it reads the prompt on stdin and prints the answer | Any other CLI or a local model. | You own the quality. |

`--second-opinion <provider>` grades each piece a second time with another AI and flags disagreements.

**Verification status.** Claude (login mode): 6 of 6, 12 of 12 over repeated runs. DeepSeek V4 Pro: 6 of 6 in two runs by the maintainer (2026-12-12, and 2026-12-13 through the installed package with `bookofcode calibrate`). That is six easy cases with one clear answer each, so it shows the connection and basic judgment work, not that every grade on real code is right. Its output used more than twice the tokens it read, because the model thinks before answering; check `bookofcode estimate` and set a `--budget`. Kimi K2.6: the adapter is unit-tested but has not been run against the live service, so treat it as experimental until someone reports a result. Run `bookofcode calibrate --provider <name>` with your own key (about 10 cents) and open an issue with the output, good or bad. The Anthropic, OpenAI and Google API adapters are unit-tested only.

**Keys.** Put the key in your environment (`export DEEPSEEK_API_KEY=...`), never in `bookofcode.toml` or a file you commit. Book of Code never writes a key to disk, never prints one, and sends it only to the address of the service you chose. The cost estimates for Kimi and DeepSeek are list-price guesses that differ by host, so check your provider's page and set the real figures:

```toml
[ai.pricing]            # US dollars per million tokens: [input, output]
"deepseek-v4-pro" = [1.32, 3.96]
```

**Thinking models cost more than the estimate.** Kimi and DeepSeek think before they answer by default, the thinking is billed as output, and in a real run of 429 pieces about two thirds of the estimated total had been spent after 40 of them. The estimate warns about this. Keep a `--budget` (the run stops cleanly at the cap and carries on later without paying twice), or switch the thinking off with `--no-thinking`, which the providers document as `"thinking": {"type": "disabled"}`. Check it still grades well first: `bookofcode calibrate --provider deepseek --no-thinking`. Book of Code also gives these services four times the output room and treats an empty answer as a retryable error. For any other switch your model offers, pass it through:

```toml
[ai.extra_body]
thinking = { type = "disabled" }   # only if your model supports it
```

**Challenge with a stronger model.** Findings are challenged by a second pass; with a cheap model that pass is weaker. If you have a stronger model on another service, use it for the challenge: `challenge_provider = "anthropic"` (and `challenge_model`) under `[ai]`.

Your code is sent to the provider you choose. `run` tells you so and asks first. `.env` files, keys, lockfiles and binaries are never read.

## What you get

A **book**: Parts, then a **chapter per feature** (a feature that spans web, server and phone folders is one chapter), then **sections per flow** (an entry point and the things it uses, for example *Fetch projects → Fetch executives → Match*), then each piece of code with:

- what it is for, and **pseudocode** (checked against the parser: every call the code makes must appear, or the page says so)
- the **grade**, the reason with **cited lines** (the citations are verified to exist), a **suggestion** and **recommendations**, and the ways to do it that were weighed
- exact **measurements** (lines, complexity, nesting), what it calls, what uses it, which tests cover it

Plus a contents tree, search, grade filters, previous/next, a print stylesheet and a "changes since last run" page.

### How grading works (and what it is not)

For each piece, the AI must first state the **intent**, list **two or three viable ways** to build it with their algorithmic cost and trade-offs, choose the **most logical one at the real scale**, compare the actual code to it, and only then grade. *Best-engineered* is the default for sound code; *Under* needs a concrete failure, *Over* needs the named unnecessary structure and the simpler version. Three safeguards stand between the AI and the page, because in testing a model confidently invented problems:

1. **Quoted evidence.** Every claim must quote the code it is about, and the tool checks the quote really appears on the lines cited. An invented claim ("this is called twice") has nothing real to quote and is dropped.
2. **A challenge pass.** Every UNDER or OVER finding is handed to a *stronger* model whose only job is to prove it wrong. Real example from testing: a small model called a valid `String.replace(..., () => value)` a bug, and checked its own work and agreed; a larger model correctly pointed out that JavaScript accepts a replacer function, and the finding was marked disputed. Set `challenge_model` to choose it; `verify_findings = false` turns it off.
3. **A calibration set** (`calibration/`, `bookofcode calibrate --provider <name>`): six known cases that every prompt change is measured against (currently 6 of 6, and 12 of 12 over repeated runs).

Findings that fail a check are **kept and labelled** ("Disputed on review", low confidence), never silently removed or silently shown.

Grades are **advisory**: an AI's judgement, shown with its evidence and confidence, not a verdict. Low-confidence and disagreeing grades are flagged, never hidden.

## How features are found

Conventions first (`features/<name>`, `modules/`, `services/`, `handlers/`, `routes/`, `pages/`, `packages/`, `apps/<app>/...`, `prisma/`), merging plural and singular names. Anything else is grouped by top-level folder. Override or extend in `bookofcode.toml`:

```toml
[project]
title = "My product"
exclude = ["**/generated/**"]

[features.alias]
billing = "payments"        # fold one chapter into another

[[features.rule]]
pattern = '^lib/(?P<feature>[^/]+)/'
area = "server"

[ai]
provider = "anthropic"
model = "claude-sonnet-5-5"
budget_usd = 15
```

Languages read with full syntax trees: TypeScript, TSX, JavaScript, Python. Also read: SQL, Prisma, Markdown (as chapter summaries), JSON/YAML/TOML (as configuration). Anything else is read in plain chunks so nothing is silently dropped. A few unusual constructs can make the TypeScript reader recover from an error; those pages say so.

## Publishing

`bookofcode export` writes plain files. Open `book/index.html`, zip it, or host it anywhere static. **The book is a map of your code's logic, so keep it as private as the code.** `bookofcode publish --target surge` refuses unless you pass `--i-understand-this-is-public`, because surge.sh sites are public. Hosts that only serve files cannot run the analysis: generate locally, publish the result.

## Cost and time (measured, not promised)

Run `estimate` first; it sends nothing. As a guide, a 2,000-file TypeScript product (about 200,000 lines) comes to roughly 6,000 AI requests and 7 to 8 million tokens in, because grading re-sends the code. Unchanged code is cached and never sent again, so re-runs are close to free. Trivial code (types, constants, one-line wrappers, tests, translation tables) is documented from the parser's facts without any AI.

**Pseudocode only, grades later.** `--no-grade` writes the plain-language pseudocode and the chapter introductions and skips the engineering grades, which is the larger share of the cost (on a real 2,000-file project the estimate went from about $26 to about $7 with the same model). Both ways stay available and share one cache: run again without `--no-grade` and only the grades are added, with the pseudocode already written never paid for twice. To grade just one feature, add `--feature <name>`. In `bookofcode.toml`, `[ai] grade = false` does the same.

In login mode with Claude, extended thinking is turned off for these calls: it made each request about 14 times slower and costlier with no better answer.

## Development

```
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && mypy src
```

MIT licensed.
