import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import config  # noqa: E402


def raw(**repo):
    return {"data_dir": "/d", "repos": {"app": dict({"path": "/src/app"}, **repo)}}


class Resolve(unittest.TestCase):
    def test_defaults_and_derived_paths(self):
        cfg = config.resolve(raw(github="me/app"))
        r = cfg["repos"]["app"]
        self.assertEqual((r["default_branch"], r["hunt"], r["fix"]), ("main", True, True))
        self.assertEqual(cfg["ledgers"]["bug_hunt"], "/d/Bug Hunt/coverage.json")
        self.assertEqual(cfg["aliases"], {"app": "app"})
        self.assertEqual(cfg["without_usage"]["max_agents"], 0)
        self.assertIsNone(cfg["daily_note"])

    def test_fix_needs_github(self):
        self.assertFalse(config.resolve(raw(fix=True))["repos"]["app"]["fix"])

    def test_github_name_is_an_alias(self):
        cfg = config.resolve(raw(github="me/app-server", aliases=["srv"]))
        self.assertEqual(cfg["aliases"], {"app": "app", "srv": "app", "app-server": "app"})

    def test_rejects_bad_values(self):
        bad = [
            {"repos": {"app": {"path": "/x"}}},
            {"data_dir": "/d", "repos": {}},
            raw(github="not a slug"),
            raw(setup_copies=[["a", "../b"]]),
            raw(test_hunt={}),
            {"data_dir": "/d", "repos": {"bad name": {"path": "/x"}}},
            {"data_dir": "/d", "repos": {"a": {"path": "/x", "aliases": ["z"]}, "b": {"path": "/y", "aliases": ["z"]}}},
        ]
        for b in bad:
            with self.assertRaises(config.ConfigError, msg=b):
                config.resolve(b)

    def test_prompt_vars(self):
        cfg = config.resolve(dict(raw(agent_notes="use X"), hunt_focus=["schema drift"],
                                  reference_repos=[{"path": "/lib", "note": "contracts"}]))
        v = config.prompt_vars(cfg, "app")
        self.assertEqual(v["reference_repos"], "- `/lib` (contracts)")
        self.assertEqual(v["extra_focus"], "; schema drift")
        self.assertEqual(v["repo_notes"], "use X")
        empty = config.prompt_vars(config.resolve(raw()), "app")
        self.assertEqual((empty["reference_repos"], empty["repo_notes"]), ("None.", "None."))


if __name__ == "__main__":
    unittest.main()
