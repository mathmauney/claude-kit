---
name: local-helper
description: Use when you need the gist of a large file (over ~350 lines), need to find where something is handled across many files, need to triage a long log or test output, or need a first draft of a new boilerplate file (tests, fixtures, stubs). Hands the reading or writing to a local Ollama model so the text stays out of your context.
---

# local-helper

Four MCP tools run a small local model (qwen3:14b by default) on this machine. They are cheap ways to read, never a source of truth.

| Tool | Use it for |
| --- | --- |
| `summarize_file(path, focus?)` | Getting oriented in a large or unfamiliar file. Returns a summary plus line anchors taken from the file itself. |
| `ask_files(question, paths \| glob \| text)` | "Where is X handled?" across many files; triaging a long log or test run. For command output, redirect it to a file and pass the path. |
| `write_file_draft(path, instructions, context_paths?)` | First drafts of NEW tests, fixtures, stubs, boilerplate. Writes to disk; you get the path and outline, not the code. |
| `ask_local(prompt, context?)` | Small one-off jobs: naming ideas, regex drafts, classifying short text. |

## Do not delegate

- Code you are about to edit: Read that range yourself.
- Subtle reasoning: concurrency, security, numerical correctness, anything where a wrong answer is costly.
- Small files: reading them directly is cheaper than a local call.

## Always

- Treat answers as leads. Before acting, confirm with a ranged Read (offset/limit) at the anchors or citations.
- Inspect or run a drafted file before calling the work done. A `.draft` (or `.draft.N`) file means the target already existed: compare, then rename it yourself. Use absolute paths in every tool call.
- If an answer is vague or contradicts itself, retry once with `model: "strong"`.

## The Read gate

Reads of text files with 350+ lines and no offset/limit are denied while Ollama is running. Use `summarize_file`, or Read with offset/limit. If you truly need the whole file, Read it with an explicit limit. If a local tool says the model is unavailable, read the file yourself in ranges.
