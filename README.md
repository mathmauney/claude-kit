# claude-kit

My own Claude Code mods and skills, kept in one private repository so every computer and account I use can install them. The repository is a plugin marketplace: each folder under `plugins/` is one plugin, listed in `.claude-plugin/marketplace.json`.

| Plugin | What it does |
| --- | --- |
| `attention-board` | A band above the prompt listing the other sessions waiting on your input (a permission to grant, a question, a plan to approve), by their sidebar names. Click a name to open that session. |
| `usage-guard` | Paces desktop-app sessions against the plan's limits. Each window's usage is projected to its reset: a session keeps going if usage stays under 100%, wraps up its step and asks if it won't (only once a window is 80% used), and stops at 99%. It always asks before spending extra-usage credits. Tests: `python -m unittest discover -s plugins/usage-guard/tests`. |
| `task-progress` | A band above the prompt with a progress bar for each open session's task list (`update_plan` in the desktop app, `TodoWrite` and the Task tools in a terminal), by sidebar name, this session included, one line each. Click a name to open that session. A finished list drops off, and so does a session already in attention-board's "Waiting on you" band. |
| `spare-capacity` | `/bug-hunt`, `/bug-fix` and `/test-hunt`: spend spare 5-hour-window capacity on verified bugs, small test-first fixes and mutation-checked tests across the repos in `~/.config/spare-capacity/config.json`, stopping before the window fills. Files issues and opens draft PRs only for what you pick. See `plugins/spare-capacity/README.md`. Tests: `python3 -m unittest discover -s plugins/spare-capacity/tests`. |
| `local-helper` | Hands bulk reading to a local Ollama model. Four MCP tools (`summarize_file`, `ask_files`, `write_file_draft`, `ask_local`) return short answers with line anchors taken from the file, and a hook denies un-ranged Reads of files with 350+ lines while Ollama is up. Usage report: `python plugins/local-helper/server/log.py report --since 7d`. Tests: `uv run --python 3.12 --with pytest --with "httpx>=0.27,<1" --with "mcp>=1.2,<2" pytest plugins/local-helper -q`. |

## Install on a computer

This repository is private, so the computer needs a git credential for github.com first: an SSH key on the GitHub account, or `gh auth login` then `gh auth setup-git`. Installing never prompts for one.

At the prompt of a terminal session:

```
/plugin install attention-board --marketplace mathmauney/claude-kit
```

From a shell:

```
claude plugin install attention-board --marketplace mathmauney/claude-kit
```

Answer `y` to add the marketplace, then pick the user scope. A plugin installed at the user scope loads in every session started after it, the desktop app's Code tab included.

In the desktop app, where `/plugin` does not run: click + next to the prompt box, then Plugins, Add marketplace with `mathmauney/claude-kit`, then Add plugin.

To pick up new commits later: `claude plugin marketplace update claude-kit`, then `claude plugin update attention-board@claude-kit`.

## Working on a plugin here

On the computer that holds this working copy, add the folder itself as the marketplace, so sessions read the plugins straight from it:

```
claude plugin marketplace add C:\Users\Alex\claude-kit
claude plugin install attention-board@claude-kit
```

After editing a plugin, run `/reload-plugins` in a session to load the change. Check a plugin before committing:

```
claude plugin validate plugins/<plugin>
claude plugin test plugins/<plugin>
```

## Adding a plugin

1. Put it in `plugins/<name>/`, with `.claude-plugin/plugin.json` naming it `<name>`.
2. Add an entry to `.claude-plugin/marketplace.json`: `{ "name": "<name>", "source": "./plugins/<name>" }`.
3. A skill goes in a plugin as `plugins/<name>/skills/<skill>/SKILL.md`.

## local-helper setup

Needs [Ollama](https://ollama.com) running locally and [uv](https://docs.astral.sh/uv/) on PATH.

1. `ollama pull qwen3:14b` (default) and optionally `ollama pull gpt-oss:20b` (the `strong` model).
2. Warm uv's cache once, so the MCP server starts quickly: `uv run --script <plugin dir>/server/server.py --check`.
3. Optional settings in `~/.claude/local-helper.json`, e.g. `{"model": "phi4", "num_ctx": 16384, "gate_min_lines": 500}`. Every key can also be set as `LOCAL_HELPER_<KEY>`. The context size is sent with each request, so no Modelfile is needed.
4. The Read gate hook runs `python` from PATH and needs Python 3.7 or newer. Where only `python3` exists (macOS/Linux), the gate silently stays off.
5. Turn the Read gate off for a session with `LOCAL_HELPER_GATE=off`.

Every tool call and gate decision is logged to `~/.claude/local-helper/usage.jsonl`. `python <plugin dir>/server/log.py report --since 7d` prints the measured savings.
