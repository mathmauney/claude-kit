# local-helper: design

A plugin that lets Claude Code hand bulk reading, log triage and boilerplate writing to a local Ollama model, so large files and long outputs stay out of Claude's context. Only a short answer, with line anchors taken from the file itself, comes back.

Prior art: Spotify's Portal "shunt", shunt-muse, and claude-gemini-bridge all use the same pattern. A PreToolUse hook blocks big Reads, and scripts or skills send the work to a cheaper remote model. local-helper differs in three ways. It uses a local model. Its tools are typed MCP tools rather than shell scripts. And it attaches deterministic line anchors to every result, because a helper model's line numbers are not reliable enough to edit from.

## Goals

- Claude can summarize or question a large file, many files, or a long log without reading them.
- Claude can have new boilerplate files (tests, fixtures, stubs) written to disk without the generated text entering its context.
- Claude can call the local model for small one-off jobs.
- Un-ranged Reads of large files are blocked and redirected, and the escape hatch is always available.
- Savings are measured from logged token counts, not assumed.

Non-goals for v1: the model editing existing files, the server running shell commands, gating `cat`/`head`/`Get-Content` in Bash, and backends other than Ollama.

## Components

`plugins/local-helper/` in claude-kit:

```
.claude-plugin/plugin.json   # manifest; declares the MCP server
hooks/hooks.json             # PreToolUse matcher "Read" → gate_read.py
hooks/gate_read.py
skills/local-helper/SKILL.md
server/
  server.py    # MCP stdio entry; PEP 723 inline deps (mcp, httpx); run with `uv run --script`
  ollama.py    # chat(model, system, prompt, num_ctx, timeout) → text + token counts
  chunking.py  # budget-sized chunks on line boundaries, each labelled with its line range
  outline.py   # deterministic anchors: definitions/headings → line ranges
  config.py    # defaults ← ~/.claude/local-helper.json ← LOCAL_HELPER_* env vars
  log.py       # JSONL usage log; `report` subcommand
  tools.py     # the four tools
tests/
```

Requires `uv` on PATH and Ollama at `http://localhost:11434`. A marketplace entry and a README row are added alongside it.

### Config defaults

| Key | Default |
| --- | --- |
| `model` | `qwen3:14b` |
| `strong_model` | `gpt-oss:20b` |
| `num_ctx` | 32768 |
| `timeout_s` (per model call) | 120 |
| `gate_min_lines` | 350 |
| `glob_max_files` / `glob_max_bytes` | 50 / 2 MB |
| `file_max_bytes` (`summarize_file` refuses larger files) | 2 MB |
| `secret_globs` | `*.env`, `.env*`, `*.key`, `*.pem`, `id_*`, `*secret*` |
| `ollama_url` | `http://localhost:11434` |

### ollama.py

POSTs to `/api/chat` with `stream: false` and `options.num_ctx`. It uses `httpx`, not the Ollama SDK. It returns the text, `prompt_eval_count`, `eval_count` and elapsed seconds. For Qwen models only, it sends `think: false` and also appends `/no_think` to the system prompt (for older Ollama versions that lack the flag). Errors are raised as a single `LocalModelError` type (unreachable, timeout, HTTP error).

### chunking.py

The input budget per chunk is `0.7 × num_ctx` tokens, with tokens estimated as `chars / 3.5`. It cuts at the last top-level definition boundary in the back half of the chunk, else the last blank line there, else a hard line cut. Searching only the back half keeps every chunk at least about half the budget. Each chunk carries `(start_line, end_line)` and is shown to the model with line-number prefixes. One chunk means one call. Several chunks are map-reduced: one call per chunk produces a partial summary carrying its range, then one combine call produces the answer.

### outline.py

This needs no model. Per-extension regexes cover Python (`def`, `class`), JS/TS (`function`, `class`, exported `const … =>`), Java/C# (class and method signatures), Go (`func`, `type`), Rust (`fn`, `struct`, `enum`, `impl`, `trait`) and Markdown (headings). Each anchor's end line is the line before the next anchor at the same or a shallower indent level, or the end of the file. Any other file type gets fixed 100-line windows. Anchors are the source of truth for line numbers in every file result.

## Tools

All tools take optional `model` (`"default"` | `"strong"` | an Ollama tag) and `max_words`. Every result ends with a footer:
`[local qwen3:14b · 18,400 tok in → 310 out · 14.2s]`

1. **`summarize_file(path, focus?)`**. Returns a summary, or an answer to `focus`, of at most `max_words` words (default 250). Then comes the anchor table, cut to 40 entries when there are more. Anchors whose name shares a word with `focus` are kept first, then the largest by line span, all listed in file order. Then a line: "Read with offset/limit before editing." It refuses secret-glob matches and binary files (a NUL byte in the first 8 KB).
2. **`ask_files(question, paths? | glob? | text?)`**. Takes exactly one source. It answers over the files or the pasted text, citing `file:Lstart–end` for each claim. A citation outside the ranges the model was actually given is dropped and flagged. Glob caps are enforced before any reading starts.
3. **`write_file_draft(path, instructions, context_paths?)`**. Takes up to 5 context files. It writes to `path` if no file exists there, and to `path.draft` otherwise. Writes are atomic (temp file, then rename). It returns the written path, line count, outline and a 3-line description, never the generated text.
4. **`ask_local(prompt, context?)`**. Makes a single call with no chunking. If the input is too big for `num_ctx`, it refuses rather than truncating.

## Read gate

`hooks/gate_read.py` reads the PreToolUse JSON on stdin and checks these in order. The first match decides:

1. `offset` or `limit` present → allow
2. file missing, image, PDF or `.ipynb`, or matches the secret globs → allow
3. line count < `gate_min_lines` → allow
4. Ollama unreachable (`GET /api/tags`, 300 ms timeout) → allow
5. `LOCAL_HELPER_GATE=off` → allow
6. otherwise → deny (`permissionDecision: "deny"`) with this reason:
   > `<file>` has N lines. Call `summarize_file` (optionally with a `focus`) for an overview and line anchors, then Read with offset/limit for the exact lines you need. If you truly need the whole file, Read it with an explicit limit.

Every decision is logged. The gate also applies inside subagents.

## Skill

`skills/local-helper/SKILL.md` triggers on large files, many files, long logs or test output, and new boilerplate files.

- **Delegate:** getting oriented in a large or unfamiliar file, "where is X handled" across many files, triaging a long log or test run (redirect it to a file and pass the path), first drafts of new tests, fixtures and stubs.
- **Don't delegate:** code about to be edited (Read the range instead), subtle reasoning (concurrency, security, numerical correctness), or anything where a wrong answer is costly. The local model gives leads, not facts.
- **Always:** confirm with a ranged Read before acting, and inspect or run drafted files before calling the work done.
- Retry with `model: "strong"` when an answer is vague or contradictory.

## Usage log

Each line in `~/.claude/local-helper/usage.jsonl` is one of:

```json
{"ts":"…","kind":"tool","tool":"summarize_file","model":"qwen3:14b","path":"…","lines":1240,"local_in":18400,"local_out":310,"chunks":1,"secs":14.2,"est_claude_tokens_avoided":17900,"ok":true}
{"ts":"…","kind":"gate","path":"…","lines":1240,"decision":"deny","reason":"over_threshold"}
```

`est_claude_tokens_avoided` is the estimated tokens of the input files, or of the generated file for `write_file_draft`, minus the estimated tokens of the returned result. It is 0 for `ask_local` with no context.

`uv run --script server/log.py report [--since 7d]` prints: calls and tokens avoided per tool, the gate deny rate, how many denied reads were followed within 2 minutes by `summarize_file` versus a ranged Read of the same path, median and p90 latency, and the failure count.

## Errors

A tool never crashes the server. It always returns a readable result.

- **Ollama down, timeout or HTTP error:** the result says "local model unavailable, Read the file with offset/limit instead", and the call is logged with `ok: false`.
- **Silent truncation:** if `prompt_eval_count ≥ 0.95 × num_ctx`, the call is retried once with the chunk budget halved. If it still fits badly, the result says so.
- **A chunk fails during map-reduce:** the combine step uses the chunks that succeeded, and the result names the gaps (`⚠ L400–800 not summarized`). If every chunk fails, it is treated as unavailable.
- **Caps exceeded, secret files, binary files, two or zero sources given to `ask_files`:** refused before any model call, with the counts or the reason.

## Testing

pytest, with `tests/` mirroring `server/` and `hooks/`. No test needs a live model unless it is marked `ollama`.

- `chunking`: budgets are respected, boundaries are preferred over hard cuts, line labels are contiguous and complete.
- `outline`: one fixture per language, nested definitions, the fallback windows.
- `config`: the defaults ← file ← env layering.
- `log report`: built from a fixture JSONL.
- `gate_read.py`: every allow and deny branch, driven by stdin JSON fixtures with the Ollama check stubbed. The exact deny output shape is asserted.
- `tools`: run against a fake `chat` passed in as a dependency. Covers single-chunk and map-reduce paths, the truncation retry, partial failure, citation range checking, `.draft` on existing files, atomic writes, and refusals.
- **Integration** (`-m ollama`, skipped when Ollama is unreachable): `summarize_file` on a fixture file returns its anchors and a footer.
