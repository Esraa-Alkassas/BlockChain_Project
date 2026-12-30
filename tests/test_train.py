"""Run the training command on temporary files laid out like M1's release."""
import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from poisonshield.detector import LogisticTrainer
from poisonshield.detector.train import DEV_FOLDER, main


class TrainCommandTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "data" / "train"
        self.folder.mkdir(parents=True)
        for name in ("cases.jsonl", "labels.jsonl"):
            (self.folder / name).write_bytes((DEV_FOLDER / name).read_bytes())
        self.write_manifest()

    def write_manifest(self, **changes):
        sums = {n: hashlib.sha256((self.folder / n).read_bytes()).hexdigest()
                for n in ("cases.jsonl", "labels.jsonl")}
        split = {"wallets": 1, "rows": 100, "positive": 20, "negative": 80, "checksums": sums, **changes}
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
        for change in ({"rows": 99}, {"positive": 19}, {"wallets": 2}, {"checksums": {"cases.jsonl": "0"}}):
            self.write_manifest(**change)
            self.assertEqual(self.run_command()[0], 1, change)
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
