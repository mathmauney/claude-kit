# claude-kit

My own Claude Code mods and skills, kept in one private repository so every computer and account I use can install them. The repository is a plugin marketplace: each folder under `plugins/` is one plugin, listed in `.claude-plugin/marketplace.json`.

| Plugin | What it does |
| --- | --- |
| `attention-board` | A band above the prompt listing the other sessions waiting on your input (a permission to grant, a question, a plan to approve), by their sidebar names. Click a name to open that session. |
| `usage-guard` | Paces desktop-app sessions against the plan's limits. Each window's usage is projected to its reset: a session keeps going if usage stays under 100%, wraps up its step and asks if it won't (only once a window is 80% used), and stops at 99%. It always asks before spending extra-usage credits. Tests: `python -m unittest discover -s plugins/usage-guard/tests`. |
| `task-progress` | A band above the prompt with a progress bar for each open session's task list (`update_plan` in the desktop app, `TodoWrite` and the Task tools in a terminal), by sidebar name, this session included, one line each. Click a name to open that session. A finished list drops off, and so does a session already in attention-board's "Waiting on you" band. |
| `review-kit` | PR reviews on top of `/code-review`: review against the latest target branch, new-file line numbers, one-click Approve / Request changes buttons, and a background watch that re-reviews when the author pushes. `/review-queue` starts a review session for every PR waiting on you (desktop app). See `plugins/review-kit/README.md`. Tests: `python3 -m unittest discover -s plugins/review-kit/tests`. |
| `spare-capacity` | `/bug-hunt`, `/bug-fix` and `/test-hunt`: spend spare 5-hour-window capacity on verified bugs, small test-first fixes and mutation-checked tests across the repos in `~/.config/spare-capacity/config.json`, stopping before the window fills. Files issues and opens draft PRs only for what you pick. See `plugins/spare-capacity/README.md`. Tests: `python3 -m unittest discover -s plugins/spare-capacity/tests`. |
| `ntfy-notify` | Pushes one [ntfy](https://ntfy.sh) notification when a turn that has been working for a while (10 min by default) stops to wait on you: a permission, a question, a plan, or a next-step box marked blocked (a blocked box notifies however short the turn was). Sent only once the Mac has had no input for a few minutes (3 by default), never with transcript text. The `detail` option picks what it says: `full` (sidebar name and reason, such as the box's question), `name` (sidebar name and the kind of wait) or `none` (only that a session is waiting); use `name` or `none` on a public server such as ntfy.sh. Set the topic URL and token in `/config` (the token goes to secure storage). Tests: `claude plugin test plugins/ntfy-notify`. |

## Install on a computer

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
