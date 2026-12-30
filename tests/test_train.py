"""Run the training command on temporary files laid out like M1's release."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

from poisonshield.detector import LogisticTrainer
from poisonshield.detector.train import main
from tests.release import full_release


class TrainCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        batch, labels = full_release()
        cls.files = {name: "".join(json.dumps(asdict(r)) + "\n" for r in rows).encode()
                     for name, rows in (("cases.jsonl", batch.cases), ("labels.jsonl", labels))}

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "data" / "train"
        self.folder.mkdir(parents=True)
        for name, content in self.files.items():
            (self.folder / name).write_bytes(content)
        self.write_manifest()

    def write_manifest(self, **changes):
        sums = {n: hashlib.sha256((self.folder / n).read_bytes()).hexdigest()
                for n in ("cases.jsonl", "labels.jsonl")}
        split = {"wallets": 300, "rows": 6000, "positive": 1200, "negative": 4800, "checksums": sums, **changes}
        (self.root / "data" / "manifest.json").write_text(json.dumps(
            {"schema": "ps-v2", "dataset_id": "test-only", "splits": {"train": split}}))

    def run_command(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--artifacts", str(self.root), *extra])
        return code, out.getvalue(), err.getvalue()

    def test_real_layout_trains_and_loads(self):
        code, _, err = self.run_command()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(LogisticTrainer().load(self.root / "model").info.fit_split, "train")

    def test_second_run_does_not_overwrite(self):
        self.run_command()
        self.assertEqual(self.run_command()[0], 1)

    def test_practice_model_is_dev_only(self):
        self.assertEqual(self.run_command("--practice")[0], 0)
        with self.assertRaisesRegex(ValueError, "DEV_MODEL_REJECTED"):
            LogisticTrainer().load(self.root / "practice-model")

    def test_manifest_mismatch_stops(self):
        for change in ({"rows": 5999}, {"positive": 1199}, {"wallets": 2}, {"checksums": {"cases.jsonl": "0"}}):
            self.write_manifest(**change)
            self.assertEqual(self.run_command()[0], 1, change)
            self.assertFalse((self.root / "model").exists())

    def test_missing_checksums_stop(self):
        for sums in ({}, {"cases.jsonl": hashlib.sha256(self.files["cases.jsonl"]).hexdigest()}):
            self.write_manifest(checksums=sums)
            code, _, err = self.run_command()
            self.assertEqual(code, 1)
            self.assertIn("no checksum for", err)
            self.assertFalse((self.root / "model").exists())

    def test_small_release_stops_even_if_the_manifest_agrees(self):
        for name, content in self.files.items():
            (self.folder / name).write_bytes(b"".join(content.splitlines(keepends=True)[:100]))
        self.write_manifest(wallets=5, rows=100, positive=20, negative=80)
        code, _, err = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("BAD_TRAIN_COUNTS rows", err)
        self.assertFalse((self.root / "model").exists())

    def test_leaked_target_in_cases_stops(self):
        path = self.folder / "cases.jsonl"
        rows = [{**json.loads(x), "target": 0} for x in path.read_text().splitlines()]
        path.write_text("\n".join(map(json.dumps, rows)))
        self.write_manifest()
        code, _, err = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("target", err)

    def test_missing_data_explains_itself(self):
        (self.folder / "labels.jsonl").unlink()
        code, _, err = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("labels.jsonl", err)


if __name__ == "__main__":
    unittest.main()
