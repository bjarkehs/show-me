import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

import served_html_skills as skills

HERE = Path(__file__).parent


def pick(text, *names):
    tokens, at = [], 0
    for name in names:
        at = text.index("$" + name, at)
        tokens.append({"at": at, "name": name})
        at += len(name) + 1
    return tokens


class PickedTest(unittest.TestCase):
    def test_every_picked_skill_is_asked_for_once_in_order(self):
        text = "👩‍💻 Use $show-me, $gh-stack,\n$a-b and $show-me again, then $plug:tdd. $path stays text"
        tokens = pick(text, "show-me", "gh-stack", "a-b", "show-me", "plug:tdd")
        mark = skills.saved(text, {"v": 2, "tokens": tokens})
        self.assertEqual(mark, {"v": 2, "tokens": tokens})
        self.assertEqual(tokens[0]["at"], 8, "offsets count code points: the emoji sequence is three")
        self.assertEqual(skills.check(text, mark), (["show-me", "gh-stack", "a-b", "plug:tdd"], None))
        self.assertEqual(skills.tokens(text, mark), tokens)
        self.assertEqual(skills.saved("$show-me typed out", {"v": 2, "tokens": []}), {"v": 2, "tokens": []},
                         "a $name the user did not pick is text")

    def test_tokens_must_sit_where_they_say(self):
        text = "Use $show-me then $gh-stack"
        good = pick(text, "show-me", "gh-stack")
        for tokens in ([{"at": 3, "name": "show-me"}],                      # off by one
                       [{"at": 4, "name": "show"}, {"at": 9, "name": "me"}],  # inside another token
                       list(reversed(good)),
                       [good[0], good[0]],
                       [{"at": 4, "name": "Show-Me"}],
                       [{"at": "4", "name": "show-me"}],
                       [{"at": True, "name": "show-me"}],
                       [{"at": 4}], ["show-me"], None, "show-me"):
            with self.subTest(tokens=tokens):
                with self.assertRaises(ValueError):
                    skills.saved(text, {"v": 2, "tokens": tokens})
                names, problem = skills.check(text, {"v": 2, "tokens": tokens})
                self.assertEqual(names, [])
                self.assertTrue(problem)
                self.assertEqual(skills.tokens(text, {"v": 2, "tokens": tokens}), [])
        self.assertEqual(skills.check("Use $show-me then $gh-stak", {"v": 2, "tokens": good})[0], [],
                         "edited text no longer matches")
        for mark in ({"v": 3}, {"v": 2}, {"tokens": good}, [], "v2", None):
            with self.subTest(mark=mark), self.assertRaises(ValueError):
                skills.saved(text, mark)


class MentionsTest(unittest.TestCase):
    # Comments saved by the earlier composer asked for what this parser finds; readers still check them.
    def test_shared_cases(self):
        for case in json.loads((HERE / "skill_mentions_cases.json").read_text()):
            with self.subTest(case["why"]):
                self.assertEqual(skills.mentions(case["text"]), case["names"], case["text"])

    def test_the_cap_counts_after_names_the_user_said_are_not_skills(self):
        text = "$path then $a $b $c $d"
        self.assertEqual(skills.request(text), {"v": 1, "names": ["path", "a", "b"]})
        self.assertEqual(skills.request(text, ["path", "nowhere"]), {"v": 1, "names": ["a", "b", "c"], "not": ["path"]})

    def test_earlier_requests_still_save_and_read(self):
        text = "$path then $a $b"
        self.assertEqual(skills.saved(text, {"v": 1, "not": ["path"]}), {"v": 1, "names": ["a", "b"], "not": ["path"]})

    def test_check_fails_closed(self):
        text = "Can you $show-me this"
        self.assertEqual(skills.check(text, skills.request(text)), (["show-me"], None))
        for saved in ({"v": 1, "names": ["gh-stack"]},                    # names the text does not say
                      {"v": 1, "names": []},                              # dropped a name the text says
                      {"v": 1, "names": ["show-me"], "not": ["show-me"]},
                      {"v": 1, "names": "show-me"},
                      {"v": 1, "names": [{"x": 1}]},
                      {"v": 1, "names": ["show-me"], "not": "path"},
                      {"v": 1, "names": ["show-me"], "not": [{}]},
                      {"v": 1, "names": ["Show-Me"]},
                      "show-me", None):
            with self.subTest(saved=saved):
                names, problem = skills.check(text, saved)
                self.assertEqual(names, [])
                self.assertTrue(problem)


class CatalogueTest(unittest.TestCase):
    def skill(self, folder, name=None, about="Does a thing."):
        folder.mkdir(parents=True)
        head = f"name: {name}\n" if name else ""
        (folder / "SKILL.md").write_text(f"---\n{head}description: |\n  {about}\n  More.\n---\nBody\n")

    def test_finds_personal_codex_and_enabled_plugin_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.skill(home / ".claude/skills/show-me", "show-me", "Renders pages.")
            self.skill(home / ".agents/skills/show-me")
            self.skill(home / ".codex/skills/.system/imagegen")
            self.skill(home / ".claude/skills/Upper", "Upper")
            listed, plain, off = home / "plugins/listed", home / "plugins/plain", home / "plugins/off"
            (listed / ".claude-plugin").mkdir(parents=True)
            (listed / ".claude-plugin/plugin.json").write_text(json.dumps({"skills": ["./skills/group/tdd"]}))
            self.skill(listed / "skills/group/tdd")
            self.skill(plain / "skills/design", "design")
            self.skill(off / "skills/hidden")
            (home / ".claude/plugins").mkdir(parents=True)
            (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps({"plugins": {
                f"{p.name}@market": [{"installPath": str(p)}] for p in (listed, plain, off)}}))
            (home / ".claude/settings.json").write_text(json.dumps(
                {"enabledPlugins": {"listed@market": True, "plain@market": True, "off@market": False}}))
            found = skills.catalogue(str(home))
        self.assertEqual({k: v["providers"] for k, v in found.items()}, {
            "show-me": ["claude", "codex"], "imagegen": ["codex"], "listed:tdd": ["claude"], "plain:design": ["claude"]})
        self.assertEqual(found["show-me"]["about"], "Renders pages. More.")

    def test_lists_no_codex_plugin_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.skill(home / ".codex/skills/plain", "plain")
            (home / ".codex/config.toml").write_text('[plugins."docs@market"]\nenabled = true\n')
            for market, name in (("market", "docs"), ("openai-curated-remote", "sites")):
                root = home / ".codex/plugins/cache" / market / name / "1.0.0"
                (root / ".codex-plugin").mkdir(parents=True)
                (root / ".codex-plugin/plugin.json").write_text(json.dumps({"name": name}))
                self.skill(root / "skills/edit", "edit")
            found = skills.catalogue(str(home))
        self.assertEqual({k: v["providers"] for k, v in found.items()}, {"plain": ["codex"]})

    def catalogue_within(self, home, seconds=5):
        """catalogue(home), failing the test instead of hanging when a read blocks."""
        done = {}
        worker = threading.Thread(target=lambda: done.update(found=skills.catalogue(str(home))), daemon=True)
        worker.start()
        worker.join(seconds)
        self.assertFalse(worker.is_alive(), "the catalogue blocked")
        return done["found"]

    def plugin_home(self, tmp, entry="./skills/"):
        """A home with one enabled Claude plugin named writing, holding skills/inside, and a skill outside it."""
        home = Path(tmp)
        self.skill(home / "outside", "external")
        root = home / "claude-plugins/writing"
        manifest = root / ".claude-plugin/plugin.json"
        (home / ".claude/plugins").mkdir(parents=True)
        (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps(
            {"plugins": {"writing@market": [{"installPath": str(root)}]}}))
        (home / ".claude/settings.json").write_text(json.dumps({"enabledPlugins": {"writing@market": True}}))
        self.skill(root / "skills/inside", "inside")
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"name": "writing", "skills": entry}))
        return home, root, manifest

    def test_no_skill_file_is_read_from_outside_its_plugin(self):
        for case in ("absolute path", "parent path", "folder link", "file link", "named folder with a file link",
                     "nul byte"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                home, root, manifest = self.plugin_home(tmp)
                want = ["writing:inside"]
                if case in ("absolute path", "parent path"):
                    away = str(home / "outside") if case == "absolute path" else "./../../outside"
                    manifest.write_text(json.dumps({"name": "writing", "skills": ["./skills/inside", away]}))
                elif case == "folder link":
                    (root / "skills/leak").symlink_to(home / "outside", target_is_directory=True)
                elif case == "file link":
                    (root / "skills/leak").mkdir()
                    (root / "skills/leak/SKILL.md").symlink_to(home / "outside/SKILL.md")
                elif case == "named folder with a file link":
                    (root / "direct").mkdir()
                    (root / "direct/SKILL.md").symlink_to(home / "outside/SKILL.md")
                    manifest.write_text(json.dumps({"name": "writing", "skills": "./direct"}))
                    want = []
                else:
                    manifest.write_text(json.dumps({"name": "writing", "skills": "./bad\x00path"}))
                    want = []
                self.assertEqual(sorted(self.catalogue_within(home)), want)

    def test_a_fifo_anywhere_never_blocks_the_catalogue(self):
        for where in (".claude/settings.json", ".claude/plugins/installed_plugins.json", ".claude/skills/fifo/SKILL.md",
                      "plugin skill"):
            with self.subTest(where=where), tempfile.TemporaryDirectory() as tmp:
                home, root, _ = self.plugin_home(tmp)
                path = root / "skills/fifo/SKILL.md" if where == "plugin skill" else home / where
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    path.unlink()
                os.mkfifo(path)
                self.catalogue_within(home)

    def test_a_folder_where_a_file_belongs_is_skipped_and_closed(self):
        for where in (".claude/settings.json", ".claude/plugins/installed_plugins.json", "plugin manifest"):
            for kind in ("folder", "link to a folder"):
                with self.subTest(where=where, kind=kind), tempfile.TemporaryDirectory() as tmp:
                    home, _, manifest = self.plugin_home(tmp)
                    self.skill(home / ".claude/skills/plain", "plain")
                    path = manifest if where == "plugin manifest" else home / where
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if path.exists():
                        path.unlink()
                    if kind == "folder":
                        path.mkdir()
                    else:
                        (home / "folder").mkdir()
                        path.symlink_to(home / "folder")
                    self.assertIsNone(skills._read(str(path)))
                    open_before = len(os.listdir("/dev/fd"))
                    for _ in range(5):
                        self.assertIn("plain", self.catalogue_within(home))
                    self.assertEqual(len(os.listdir("/dev/fd")), open_before, "a descriptor was left open")

    def test_leaves_out_names_a_comment_cannot_ask_for(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            plugin = home / "plugins/release-engineering-toolkit"
            self.skill(plugin / "skills/notes", "write-release-notes-from-merged-pull-requests")
            self.skill(plugin / "skills/tag", "tag")
            (home / ".claude/plugins").mkdir(parents=True)
            (home / ".claude/plugins/installed_plugins.json").write_text(json.dumps(
                {"plugins": {"release-engineering-toolkit@market": [{"installPath": str(plugin)}]}}))
            (home / ".claude/settings.json").write_text(json.dumps(
                {"enabledPlugins": {"release-engineering-toolkit@market": True}}))
            found = skills.catalogue(str(home))
        self.assertEqual(list(found), ["release-engineering-toolkit:tag"])
        long = "release-engineering-toolkit:write-release-notes-from-merged-pull-requests"
        with self.assertRaises(ValueError):
            skills.picked("$" + long, [{"at": 0, "name": long}])

    def test_a_machine_without_agents_has_no_skills(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, ".claude"))
            Path(tmp, ".claude/settings.json").write_text("not json")
            self.assertEqual(skills.catalogue(tmp), {})


if __name__ == "__main__":
    unittest.main()
