# Changelog

## 0.1.7

- No change to the tool. Releases now publish to PyPI from GitHub through trusted publishing (tests, then one build, then an upload that waits for the maintainer's approval), instead of from a laptop with a token. See RELEASING.md.

## 0.1.6

- Fixed: an AI answer that could not be read (broken JSON) was saved in the cache before it was checked, so every rerun was handed the same broken answer for free and the piece failed forever. A bad answer is now dropped from the cache, so a rerun asks again.

## 0.1.5

- The first Ctrl-C now says it is stopping and waiting for requests already sent, instead of staying silent, and that a second Ctrl-C stops at once.

## 0.1.4

- Ctrl-C and the live app's Stop now start no new AI requests at all, so a run cannot carry on by itself. A second Ctrl-C saves and exits immediately instead of waiting for the last requests.

## 0.1.3

- Ctrl-C now stops cleanly: no traceback, everything finished is saved, the partial book is written, and a rerun carries on without paying twice.
- `--no-thinking` (Kimi and DeepSeek): switch off the model's thinking before it answers. Both models think by default, the thinking is billed as output, and one real run cost far more than the estimate. Also available on `bookofcode calibrate`, so quality can be checked first. Not yet verified against the live services.
- The estimate now warns when the model thinks, because its guess is too low in that case.

## 0.1.2

- `--no-grade` (or `[ai] grade = false`): write the pseudocode and chapters without engineering grades. Run again without it to add grades later; pseudocode already written is not asked for again. A chapter written without grades is rewritten when grades are added, and never lists strengths or concerns it has no basis for.
- Fixed the cost estimate, which counted pseudocode again for pieces that already had it.

## 0.1.1

- The `openai` package is now installed by default, so Kimi, DeepSeek and OpenAI work without an extra step.
- `bookofcode calibrate --provider <name>`: the six-case self-test now ships inside the package, so anyone can check a model with their own key.

## 0.1.0

First release.

- Reads TypeScript, TSX, JavaScript, Python, SQL, Prisma, Markdown and config files; links imports and calls; groups code into feature chapters and flows.
- Writes a static HTML book and the same chapters as Markdown. Works with no AI at all.
- Optional AI pseudocode and advisory grades: Anthropic, OpenAI, Kimi K2.6, DeepSeek V4 Pro, Google, any OpenAI-compatible service, the Claude CLI login, or any command.
- Every claim must quote the code it is about; every Under- or Over-engineered finding is challenged by a second pass; a calibration set measures the prompts.
- DeepSeek V4 Pro verified on the calibration set (6 of 6, two runs). Kimi K2.6, OpenAI, Anthropic API and Google API adapters are unit-tested but not yet verified against the live services.
- Cached, resumable, budget-capped runs; cost estimate before anything is sent.
- Live local app (localhost only, token protected) and a static export.
