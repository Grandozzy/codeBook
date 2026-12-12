# Changelog

## 0.1.0

First release.

- Reads TypeScript, TSX, JavaScript, Python, SQL, Prisma, Markdown and config files; links imports and calls; groups code into feature chapters and flows.
- Writes a static HTML book and the same chapters as Markdown. Works with no AI at all.
- Optional AI pseudocode and advisory grades: Anthropic, OpenAI, Kimi K2.6, DeepSeek V4 Pro, Google, any OpenAI-compatible service, the Claude CLI login, or any command.
- Every claim must quote the code it is about; every Under- or Over-engineered finding is challenged by a second pass; a calibration set measures the prompts.
- DeepSeek V4 Pro verified on the calibration set (6 of 6). Kimi K2.6, OpenAI, Anthropic API and Google API adapters are unit-tested but not yet verified against the live services.
- Cached, resumable, budget-capped runs; cost estimate before anything is sent.
- Live local app (localhost only, token protected) and a static export.
