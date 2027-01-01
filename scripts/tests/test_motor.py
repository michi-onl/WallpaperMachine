"""`motor.merge`: branches land on the tag, merged ones are named, and a conflict leaves no half-merged tree."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import motor


class MergeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.git("init", "--quiet", "--initial-branch=main")
        for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false"),
                           ("core.hooksPath", "/dev/null")):
            self.git("config", key, value)
        self.commit("file", "base")
        self.git("branch", "base")

    def git(self, *arguments):
        return motor.git(*arguments, root=self.root)

    def commit(self, name, text):
        (self.root / name).write_text(text)
        self.git("add", name)
        self.git("commit", "--quiet", "-m", text)

    def branch(self, name, file, text):
        self.git("checkout", "--quiet", "-b", name, "base")
        self.commit(file, text)

    def test_merges_and_names_a_branch_the_release_already_contains(self):
        self.branch("one", "one", "1")
        self.branch("two", "two", "2")
        self.git("checkout", "--quiet", "main")
        self.commit("two", "2")
        self.git("tag", "v1.0.0")
        self.assertEqual(motor.merge("v1.0.0", ["one", "two"], root=self.root), ["two"])
        self.assertEqual((self.root / "one").read_text(), "1")

    def test_a_conflict_stops_clean_and_its_resolution_is_reused(self):
        self.branch("one", "file", "1")
        self.branch("two", "file", "2")
        self.git("tag", "v1.0.0", "base")
        with self.assertRaisesRegex(motor.MotorError, "two does not merge onto v1.0.0: file"):
            motor.merge("v1.0.0", ["one", "two"], root=self.root)
        self.assertEqual(self.git("status", "--porcelain"), "")

        self.git("config", "rerere.enabled", "true")
        motor.git("merge", "two", root=self.root, check=False)
        self.commit("file", "resolved")
        motor.merge("v1.0.0", ["one", "two"], root=self.root)
        self.assertEqual((self.root / "file").read_text(), "resolved")


if __name__ == "__main__":
    unittest.main()
