#!/usr/bin/env python3
"""Configuration for the spare-capacity skills (/bug-hunt, /bug-fix, /test-hunt).

The config lives at $SPARE_CAPACITY_CONFIG, else ~/.config/spare-capacity/config.json.
See config.example.json in the plugin root for every field.
"""
import argparse
import json
import os
import re
import sys

DEFAULT_PATH = "~/.config/spare-capacity/config.json"
REPO_NAME = re.compile(r"[A-Za-z0-9._-]+")
GITHUB_SLUG = re.compile(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+")
DEFAULT_DATA_RULES = [
    "Don't read real user, customer or production data, keys or `.env` files. Use synthetic inputs.",
]
SAFE_PATH = "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"
FOLDERS = {"bug_hunt": "Bug Hunt", "bug_fix": "Bug Fix", "test_hunt": "Test Hunt"}


class ConfigError(ValueError):
    pass


def config_path():
    return os.path.expanduser(os.environ.get("SPARE_CAPACITY_CONFIG") or DEFAULT_PATH)


def _path(value):
    return os.path.abspath(os.path.expanduser(value)) if value else value


def resolve(raw):
    """Validate a raw config dict and fill in defaults and derived paths."""
    if not isinstance(raw, dict):
        raise ConfigError("config must be a JSON object")
    if not raw.get("data_dir"):
        raise ConfigError("data_dir is required")
    repos = raw.get("repos")
    if not isinstance(repos, dict) or not repos:
        raise ConfigError("repos must be a non-empty object")
    data_dir = _path(raw["data_dir"])
    cfg = {
        "data_dir": data_dir,
        "dirs": {k: os.path.join(data_dir, v) for k, v in FOLDERS.items()},
        "daily_note": None,
        "safe_path": raw.get("safe_path") or SAFE_PATH,
        "reference_repos": [],
        "hunt_focus": list(raw.get("hunt_focus") or []),
        "data_rules": list(raw.get("data_rules") or DEFAULT_DATA_RULES),
        "labels": {"auto_fix": "auto-fix", "needs_decision": "needs-decision"},
        "without_usage": {"max_agents": 0},
        "repos": {},
    }
    cfg["ledgers"] = {
        "bug_hunt": os.path.join(cfg["dirs"]["bug_hunt"], "coverage.json"),
        "bug_fix": os.path.join(cfg["dirs"]["bug_fix"], "ledger.json"),
        "test_hunt": os.path.join(cfg["dirs"]["test_hunt"], "coverage.json"),
    }
    cfg["labels"].update(raw.get("labels") or {})
    cfg["without_usage"].update(raw.get("without_usage") or {})
    if not isinstance(cfg["without_usage"]["max_agents"], int) or cfg["without_usage"]["max_agents"] < 0:
        raise ConfigError("without_usage.max_agents must be a non-negative integer")
    dn = raw.get("daily_note")
    if dn:
        if not dn.get("dir"):
            raise ConfigError("daily_note.dir is required when daily_note is set")
        cfg["daily_note"] = {"dir": _path(dn["dir"]), "template": _path(dn.get("template")),
                             "section": dn.get("section") or "## Notes",
                             "link_prefix": dn.get("link_prefix")}
    for ref in raw.get("reference_repos") or []:
        if not ref.get("path"):
            raise ConfigError("every reference_repos entry needs a path")
        cfg["reference_repos"].append({"path": _path(ref["path"]), "note": ref.get("note") or "read-only reference"})
    aliases = {}
    for name, r in repos.items():
        if not REPO_NAME.fullmatch(name):
            raise ConfigError("repo name %r must match [A-Za-z0-9._-]+" % name)
        if not r.get("path"):
            raise ConfigError("repo %s needs a path" % name)
        gh = r.get("github")
        if gh is not None and not GITHUB_SLUG.fullmatch(gh):
            raise ConfigError("repo %s: github must look like owner/name, got %r" % (name, gh))
        th = r.get("test_hunt")
        if th is not None and not th.get("run_note"):
            raise ConfigError("repo %s: test_hunt needs a run_note" % name)
        out = {
            "path": _path(r["path"]),
            "github": gh,
            "default_branch": r.get("default_branch") or "main",
            "aliases": list(r.get("aliases") or []),
            "hunt": r.get("hunt", True),
            "fix": r.get("fix", gh is not None) and gh is not None,
            "python": _path(r.get("python")),
            "setup_copies": [list(pair) for pair in r.get("setup_copies") or []],
            "agent_notes": r.get("agent_notes") or "",
            "test_hunt": th,
        }
        for src, dst in out["setup_copies"]:
            for rel in (src, dst):
                if os.path.isabs(rel) or ".." in rel.split("/"):
                    raise ConfigError("repo %s: setup_copies paths must be repo-relative, got %r" % (name, rel))
        for alias in [name] + out["aliases"] + ([gh.split("/")[1]] if gh else []):
            if aliases.get(alias, name) != name:
                raise ConfigError("alias %r names both %s and %s" % (alias, aliases[alias], name))
            aliases[alias] = name
        cfg["repos"][name] = out
    cfg["aliases"] = aliases
    return cfg


def load(path=None):
    path = path or config_path()
    try:
        with open(path) as f:
            raw = json.load(f)
    except FileNotFoundError:
        raise ConfigError("no config at %s; copy config.example.json from the plugin and edit it" % path)
    except json.JSONDecodeError as e:
        raise ConfigError("config %s is not valid JSON: %s" % (path, e))
    return resolve(raw)


def prompt_vars(cfg, repo):
    """Text blocks the skills substitute into subagent prompts for one repo."""
    r = cfg["repos"][repo]
    refs = cfg["reference_repos"]
    return {
        "reference_repos": "\n".join("- `%s` (%s)" % (x["path"], x["note"]) for x in refs) or "None.",
        "reference_paths": ", ".join("`%s`" % x["path"] for x in refs) or "none",
        "extra_focus": "".join("; %s" % f for f in cfg["hunt_focus"]),
        "extra_focus_list": "\n".join("- %s" % f for f in cfg["hunt_focus"]) or "- (none configured)",
        "data_rules": "\n".join("- %s" % d for d in cfg["data_rules"]),
        "repo_notes": r["agent_notes"] or "None.",
        "safe_path": cfg["safe_path"],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", default=None)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    pv = sub.add_parser("prompt-vars")
    pv.add_argument("--repo", required=True)
    args = p.parse_args()
    try:
        cfg = load(args.config)
        if args.cmd == "show":
            print(json.dumps(cfg, indent=2))
        else:
            if args.repo not in cfg["repos"]:
                raise ConfigError("unknown repo %r" % args.repo)
            print(json.dumps(prompt_vars(cfg, args.repo), indent=2))
    except ConfigError as e:
        print("config: %s" % e, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
