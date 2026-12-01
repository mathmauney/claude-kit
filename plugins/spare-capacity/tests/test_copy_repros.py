import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import copy_repros as C  # noqa: E402


def write(path, text="x = 1\n"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


class CopyRepros(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.realpath(self.tmp.name)
        self.src = os.path.join(root, "scratch (files)_verify_1")
        self.dst = os.path.join(root, "vault dir", "repros", "1")
        self.outside = os.path.join(root, "secret", "config.yml")
        write(self.outside, "secrets: {key: LIVE}\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_copies_source_files_and_keeps_layout(self):
        write(os.path.join(self.src, "test_x.py"))
        write(os.path.join(self.src, "sub", "notes.MD"), "# notes\n")
        copied = C.copy_repros(self.src, self.dst)
        self.assertEqual(sorted(copied), ["sub/notes.MD", "test_x.py"])
        self.assertTrue(os.path.isfile(os.path.join(self.dst, "sub", "notes.MD")))

    def test_skips_file_symlinks_even_with_allowed_extension(self):
        write(os.path.join(self.src, "test_x.py"))
        os.symlink(self.outside, os.path.join(self.src, "cfg.json"))
        copied = C.copy_repros(self.src, self.dst)
        self.assertEqual(copied, ["test_x.py"])
        self.assertFalse(os.path.exists(os.path.join(self.dst, "cfg.json")))

    def test_dangling_symlink_does_not_abort(self):
        write(os.path.join(self.src, "test_x.py"))
        os.symlink(os.path.join(self.src, "gone.py"), os.path.join(self.src, "dangling.py"))
        self.assertEqual(C.copy_repros(self.src, self.dst), ["test_x.py"])

    def test_skips_dependency_dirs_hidden_dirs_data_and_big_files(self):
        write(os.path.join(self.src, "keep.py"))
        write(os.path.join(self.src, "node_modules", "lib.js"))
        write(os.path.join(self.src, "venv", "site.py"))
        write(os.path.join(self.src, ".cache", "x.py"))
        write(os.path.join(self.src, "test.db"), "binary")
        write(os.path.join(self.src, "huge.py"), "#" * (C.MAX_FILE_BYTES + 1))
        self.assertEqual(C.copy_repros(self.src, self.dst), ["keep.py"])

    def test_caps_number_of_files(self):
        for i in range(C.MAX_FILES + 5):
            write(os.path.join(self.src, "f%03d.py" % i))
        self.assertEqual(len(C.copy_repros(self.src, self.dst)), C.MAX_FILES)

    def test_missing_source_copies_nothing(self):
        self.assertEqual(C.copy_repros(os.path.join(self.src, "nope"), self.dst), [])
        self.assertFalse(os.path.exists(self.dst))


if __name__ == "__main__":
    unittest.main()
