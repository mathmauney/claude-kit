import json
import os

DEMO = {"demo-ui": "ui", "demo-api": "api", "demo-engine": "engine"}


def write_config(directory, repos=None, **extra):
    """Write a config for the demo repos into directory and return its path."""
    repos = repos or {name: {"path": os.path.join(directory, name), "github": "acme/" + name, "aliases": [alias]}
                      for name, alias in DEMO.items()}
    cfg = dict({"data_dir": os.path.join(directory, "data"), "repos": repos}, **extra)
    path = os.path.join(directory, "config.json")
    with open(path, "w") as f:
        json.dump(cfg, f)
    return path
