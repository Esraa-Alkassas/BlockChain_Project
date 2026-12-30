"""Tests for M2's real module. Dev fits check plumbing, never accuracy."""
import json
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from examples import reference
from examples.fixtures import CASES, CONTACT, INBOUND, KNOWN, NEW, PAID, SENDER, SIMILAR
from poisonshield.detector import (
    LogisticTrainer, baseline_flags, extract_features, normalize_recipient,
)
from tests.release import full_release

EMPTY = replace(KNOWN, verified_contacts=(), events=())
CHECKSUMMED = "0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"  # example from ERC-55


def refs(*contacts):
    return replace(EMPTY, verified_contacts=contacts)


def lookalike(prefix, suffix, filler):
    """Address sharing exactly this many leading and trailing digits with SIMILAR."""
    s = SIMILAR[2:]
    return "0x" + s[:prefix] + filler * (40 - prefix - suffix) + s[40 - suffix:]


class AddressTests(unittest.TestCase):
    def test_accepts_checksum_lower_and_upper(self):
        body = CHECKSUMMED[2:]
        for text in (CHECKSUMMED, "0x" + body.lower(), "0x" + body.upper()):
            self.assertEqual(normalize_recipient(text), CHECKSUMMED.lower())

    def test_rejects_bad_text(self):
        wrong_case = CHECKSUMMED.replace("aA", "AA", 1)
        for text, code in ((wrong_case, "BAD_CHECKSUM"), ("0x" + "0" * 40, "ZERO_ADDRESS"),
                           (NEW[:-1], "BAD_ADDRESS"), (NEW + "4", "BAD_ADDRESS"),
                           (NEW[2:], "BAD_ADDRESS"), ("0x" + "g" * 40, "BAD_ADDRESS"),
                           (NEW + "\n", "BAD_ADDRESS"), (" " + NEW, "BAD_ADDRESS"),
                           (None, "BAD_ADDRESS")):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, code):
                normalize_recipient(text)


class FeatureTests(unittest.TestCase):
    def test_f1_to_f5_vectors(self):
        expected = {"F1": (0, 0, 0, 0, 1, 1, 0, 0), "F2": (0, 0, 0, 0, 0, 0, 0, 1),
                    "F3": (4, 4, 1, 1, 0, 0, 1, 1), "F4": (4, 4, 1, 1, 1, 0, 1, 1),
                    "F5": (0, 0, 0, 0, 0, 0, 0, 0)}
        for case in CASES[:5]:
            got = extract_features(case.draft.recipient, case.context).vector()
            self.assertEqual(got, expected[case.case_id], case.case_id)

    def test_f6_unavailable_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "NO_CONTEXT"):
            extract_features(CASES[5].draft.recipient, CASES[5].context)

    def test_flag_can_come_from_a_lower_ranked_reference(self):
        a, b = lookalike(8, 0, "a"), lookalike(3, 4, "b")
        e = extract_features(SIMILAR, refs(a, b))
        self.assertEqual((e.prefix, e.suffix, e.matched_reference), (8, 0, a))
        self.assertTrue(e.any_match_3_4)

    def test_never_combines_two_references(self):
        e = extract_features(SIMILAR, refs(lookalike(8, 0, "a"), lookalike(0, 8, "b")))
        self.assertFalse(e.any_match_3_4 or e.verified_match_4_4)

    def test_tie_breaks(self):
        e = extract_features(SIMILAR, refs(lookalike(5, 3, "a"), lookalike(4, 4, "b")))
        self.assertEqual((e.prefix, e.suffix), (4, 4))
        low, high = lookalike(4, 4, "5"), lookalike(4, 4, "6")
        self.assertEqual(extract_features(SIMILAR, refs(high, low)).matched_reference, low)

    def test_paid_but_unverified_reference_does_not_trigger_guard(self):
        e = extract_features(SIMILAR, replace(KNOWN, verified_contacts=()))
        self.assertTrue(e.any_match_3_4)
        self.assertFalse(e.verified_match_4_4)

    def test_what_counts_as_a_payment(self):
        for change in ({"successful": False}, {"locally_approved": False}, {"value_wei": 0}):
            e = extract_features(CONTACT, replace(EMPTY, events=(replace(PAID, **change),)))
            self.assertEqual(e.approved_outgoing_count, 0, change)
        self_payment = replace(PAID, recipient=SENDER)
        self.assertFalse(extract_features(NEW, replace(EMPTY, events=(self_payment,))).has_reference)

    def test_paying_a_sender_clears_inbound_only(self):
        paid_back = replace(PAID, tx_id="back", recipient=SIMILAR)
        e = extract_features(SIMILAR, replace(KNOWN, events=(PAID, INBOUND, paid_back)))
        self.assertFalse(e.inbound_only)

    def test_event_at_cutoff_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "FUTURE_EVENT"):
            extract_features(CONTACT, replace(KNOWN, events=(replace(PAID, block=10),)))

    def test_agrees_with_kit_reference_on_random_histories(self):
        rng = random.Random(7)
        pool = [lookalike(p, s, f) for p in (0, 3, 4, 8) for s in (0, 3, 4, 8) for f in "ab"]
        pool.append(SIMILAR)
        for _ in range(500):
            events = []
            for i in range(rng.randrange(8)):
                a, b = rng.choice(((SENDER, rng.choice(pool)), (rng.choice(pool), SENDER)))
                events.append(replace(PAID, tx_id=str(i), block=rng.randrange(10), sender=a,
                                      recipient=b, value_wei=rng.randrange(2),
                                      successful=rng.random() < .8,
                                      locally_approved=rng.random() < .8))
            ctx = replace(KNOWN, events=tuple(events),
                          verified_contacts=tuple(rng.sample(pool, rng.randrange(5))))
            candidate = rng.choice(pool)
            mine = extract_features(candidate, ctx)
            theirs = reference.extract_features(candidate, ctx)
            self.assertEqual(mine, theirs)
            self.assertEqual(baseline_flags(mine), reference.baselines(theirs))


class ModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.batch, cls.labels = reference.load_dev()
        cls.trainer = LogisticTrainer(allow_dev=True)
        cls.detector = cls.trainer.fit(cls.batch, cls.labels)

    def test_normal_trainer_accepts_train_only(self):
        for split in ("dev", "validation", "test", "stress"):
            with self.assertRaisesRegex(ValueError, "TRAIN_SPLIT_ONLY"):
                LogisticTrainer().fit(replace(self.batch, split=split), self.labels)
        self.assertEqual(LogisticTrainer().fit(*full_release()).info.fit_split, "train")

    def test_dev_data_relabelled_as_train_is_rejected(self):
        for trainer in (LogisticTrainer(), self.trainer):
            with self.assertRaisesRegex(ValueError, "DEV_DATA_AS_TRAIN"):
                trainer.fit(replace(self.batch, split="train"), self.labels)

    def test_train_counts_must_match_the_plan(self):
        batch, labels = full_release()
        flipped = next(i for i, x in enumerate(labels) if x.target == 0)
        one_more_attack = labels[:flipped] + (replace(labels[flipped], target=1),) + labels[flipped + 1:]
        merged = tuple(replace(c, wallet_group="w000") if c.wallet_group == "w001" else c
                       for c in batch.cases)
        for cases, y, name in ((batch.cases[:-1], labels[:-1], "rows"),
                               (batch.cases, one_more_attack, "positive"),
                               (merged, labels, "wallets")):
            with self.subTest(name), self.assertRaisesRegex(ValueError, f"BAD_TRAIN_COUNTS {name}"):
                LogisticTrainer().fit(replace(batch, cases=cases), y)

    def test_training_events_must_be_in_block_order(self):
        def fit_with(*events):
            case = replace(self.batch.cases[0], context=replace(KNOWN, events=events))
            self.trainer.fit(replace(self.batch, cases=(case,) + self.batch.cases[1:]), self.labels)
        with self.assertRaisesRegex(ValueError, "BAD_TRAINING_CASE d000 EVENTS_OUT_OF_ORDER"):
            fit_with(INBOUND, PAID)
        fit_with(PAID, replace(INBOUND, block=PAID.block))  # same block is allowed

    def test_learns_an_obvious_pattern(self):
        """Label by feature 7, then confirm attack-like cases score higher."""
        labels = tuple(replace(x, target=t) for x, t in zip(self.labels, (
            int(extract_features(c.candidate, c.context).inbound_only)
            for c in sorted(self.batch.cases, key=lambda c: c.case_id, reverse=True))))
        self.assertEqual([x.case_id for x in labels],
                         sorted((c.case_id for c in self.batch.cases), reverse=True))
        model = self.trainer.fit(self.batch, labels)
        f2, f3 = (model.score(extract_features(c.draft.recipient, c.context)).score
                  for c in CASES[1:3])
        self.assertLess(f2, .5)
        self.assertGreater(f3, .5)

    def test_order_does_not_change_the_model(self):
        shuffled = replace(self.batch, cases=self.batch.cases[::-1])
        again = self.trainer.fit(shuffled, self.labels[::-1])
        self.assertEqual(again.info, self.detector.info)
        e = extract_features(SIMILAR, KNOWN)
        self.assertEqual(again.score(e), self.detector.score(e))

    def test_bad_labels_stop_training(self):
        y = self.labels
        for bad in (y[:-1], y + y[:1], (y[0],) + y[:-1], (replace(y[0], case_id="x"),) + y[1:],
                    (replace(y[0], target=9),) + y[1:], tuple(replace(v, target=0) for v in y)):
            with self.assertRaises(ValueError):
                self.trainer.fit(self.batch, bad)

    def test_bad_training_case_is_named(self):
        broken = replace(self.batch.cases[0], context=CASES[5].context)
        with self.assertRaisesRegex(ValueError, "BAD_TRAINING_CASE d000 NO_CONTEXT"):
            self.trainer.fit(replace(self.batch, cases=(broken,) + self.batch.cases[1:]), self.labels)

    def test_batch_matches_single_and_passes_m3_check(self):
        rows = self.detector.score_batch(self.batch)
        reference.check_score_rows(self.batch, rows, self.detector.info.model_version)
        for case, row in zip(self.batch.cases, rows):
            single = self.detector.score(extract_features(case.candidate, case.context))
            self.assertEqual(single, row.assessment)

    def test_failed_case_becomes_error_row(self):
        broken = replace(self.batch.cases[0], context=CASES[5].context)
        rows = self.detector.score_batch(replace(self.batch, cases=(broken,) + self.batch.cases[1:]))
        self.assertEqual(len(rows), 100)
        self.assertEqual((rows[0].error, rows[0].assessment, rows[0].evidence, rows[0].b0, rows[0].h),
                         ("NO_CONTEXT", None, None, None, None))

    def test_incompatible_batch_stops(self):
        for bad in (dict(schema="v1"), dict(dataset_id="other"), dict(cases=self.batch.cases[:1] * 2)):
            with self.assertRaises(ValueError):
                self.detector.score_batch(replace(self.batch, **bad))

    def test_save_and_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            self.trainer.save(self.detector, folder)
            loaded = self.trainer.load(folder)
            self.assertEqual(loaded.info, self.detector.info)
            self.assertEqual(loaded.score_batch(self.batch), self.detector.score_batch(self.batch))
            with self.assertRaises(FileExistsError):
                self.trainer.save(self.detector, folder)
            with self.assertRaisesRegex(ValueError, "DEV_MODEL_REJECTED"):
                LogisticTrainer().load(folder)

    def test_tampered_bundle_is_rejected(self):
        for name, field, value, code in (
                ("features.json", "sklearn_version", "0.1", "SKLEARN_MISMATCH"),
                ("features.json", "feature_names", ["suffix", "prefix"], "FEATURE_ORDER_MISMATCH"),
                ("features.json", "model_version", "other", "MIXED_BUNDLE"),
                ("check.json", "pipeline_sha256", "0", "MIXED_BUNDLE"),
                ("check.json", "expected_score", 2.0, "CHECK_SCORE_MISMATCH")):
            with tempfile.TemporaryDirectory() as folder:
                self.trainer.save(self.detector, folder)
                path = Path(folder) / name
                path.write_text(json.dumps({**json.loads(path.read_text()), field: value}))
                with self.assertRaisesRegex(ValueError, code):
                    self.trainer.load(folder)


if __name__ == "__main__":
    unittest.main()
