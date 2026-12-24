from dataclasses import asdict, replace
import json
import unittest

from examples.fixtures import BASE, CASES, CONTACT, INBOUND, KNOWN, NEW, PAID, SIMILAR
from examples.reference import (
    DEV, DEMO_POLICY, baselines, check_score_rows, choose_cutoff, extract_features,
    join_labels, load_dev, mock_review, mock_score_rows, read_jsonl, preview_predictions,
)
from examples.wallet_double import CountingAdapter, OneReview
from poisonshield.shared.contracts import FEATURES, ProfileRule, Status


class M1DataTests(unittest.TestCase):
    def test_six_reviews(self):
        states = [mock_review(c.draft, c.context).decision.status.value for c in CASES]
        self.assertEqual(states, ["REVIEW", "REVIEW", "VERIFY", "REVIEW", "REVIEW", "UNAVAILABLE"])

    def test_dev_split_and_separate_labels(self):
        batch, labels = load_dev()
        self.assertEqual((len(batch.cases), len(labels), batch.split), (100, 100, "dev"))
        self.assertEqual(set(join_labels(batch, labels)), {0, 1})
        self.assertEqual(join_labels(batch, labels), join_labels(batch, labels[::-1]))
        for case in batch.cases:
            self.assertNotIn("target", asdict(case))
            self.assertNotIn("wallet_group", asdict(case.context))

    def test_missing_extra_duplicate_labels(self):
        b, y = load_dev()
        for invalid in (y[:-1], y + y[:1], (y[0],)+y[:-1], (replace(y[0], target=9),)+y[1:]):
            with self.assertRaises(ValueError):
                join_labels(b, invalid)

    def test_chronology_and_event_identity(self):
        for events in ((replace(PAID, block=10),), (PAID, PAID)):
            d = mock_review(BASE, replace(KNOWN, events=events)).decision
            self.assertEqual(d.status, Status.UNAVAILABLE)

    def test_empty_vs_unavailable(self):
        empty, down = [mock_review(c.draft, c.context) for c in CASES[-2:]]
        self.assertFalse(empty.evidence.has_reference)
        self.assertIsNone(down.decision.assessment)
        self.assertIsNone(down.decision.selection)
        self.assertIsNone(down.evidence)


class M2DetectorTests(unittest.TestCase):
    def test_same_observations_except_contact(self):
        c, d = CASES[2:4]
        self.assertEqual(c.draft, d.draft)
        self.assertEqual(c.context.events, d.context.events)
        e, f = [extract_features(x.draft.recipient, x.context) for x in (c, d)]
        self.assertEqual(e.vector(), (4, 4, 1, 1, 0, 0, 1, 1))
        self.assertEqual(f.vector(), (4, 4, 1, 1, 1, 0, 1, 1))
        self.assertEqual(baselines(e), (True, True))
        self.assertEqual(baselines(f), (True, False))
        self.assertEqual((e.matched_reference, e.guard_reference), (CONTACT, CONTACT))
        self.assertEqual(len(FEATURES), 8)

    def test_never_combine_different_references(self):
        a, b = CONTACT[:-4] + "ffff", "0x0000" + CONTACT[6:]
        c = replace(KNOWN, verified_contacts=(a,b), events=())
        e = extract_features(SIMILAR, c)
        self.assertFalse(e.any_match_3_4 or e.verified_match_4_4)

    def test_exact_match_is_not_lookalike(self):
        e = extract_features(CONTACT, KNOWN)
        self.assertTrue(e.exact_verified)
        self.assertEqual(e.approved_outgoing_count, 1)
        self.assertFalse(e.any_match_3_4)

    def test_unapproved_and_failed_events(self):
        for event in (replace(PAID, successful=False), replace(PAID, locally_approved=False)):
            self.assertEqual(extract_features(CONTACT, replace(KNOWN, events=(event,))).approved_outgoing_count, 0)


class M3PolicyTests(unittest.TestCase):
    def test_call_boundary_and_inbound(self):
        paid = tuple(replace(PAID, tx_id=str(i), recipient="0x"+format(1000+i, "040x"))
                     for i in range(5))
        for n, expected in ((4,"sparse"),(5,"established")):
            ctx = replace(KNOWN, events=paid[:n]+(INBOUND, replace(paid[0],tx_id="repeat")))
            self.assertEqual(choose_cutoff(ctx, DEMO_POLICY).profile, expected)

    def test_equal_score_warns(self):
        self.assertEqual(mock_review(BASE, KNOWN, score=.55).decision.status, Status.VERIFY)

    def test_guard_with_low_score(self):
        c = CASES[2]
        d = mock_review(c.draft, c.context, score=0).decision
        self.assertTrue(d.mandatory_verification)
        self.assertEqual(d.status, Status.VERIFY)

    def test_fallback(self):
        p = replace(DEMO_POLICY, sparse=ProfileRule(None, 3, 100, "LOW_SUPPORT"))
        sel = choose_cutoff(KNOWN, p)
        self.assertEqual((sel.threshold, sel.fallback_reason), (.60,"LOW_SUPPORT"))

    def test_version_and_numeric_failure(self):
        for args in (dict(model_version="wrong"), dict(score=float("nan")), dict(score=2.0)):
            self.assertEqual(mock_review(BASE, KNOWN, **args).decision.status, Status.UNAVAILABLE)

    def test_paired_predictions_ignore_order_and_preserve_error_rows(self):
        b, _ = load_dev()
        rows = tuple(mock_score_rows(b))
        pred = preview_predictions(b, rows[::-1])
        self.assertEqual(read_jsonl(DEV / "predictions.jsonl"), [asdict(r) for r in pred])
        self.assertFalse(pred[2].b1)
        self.assertTrue(pred[2].b2)
        for r in pred:
            self.assertNotIn("target", asdict(r))
            self.assertEqual(r.b1, r.score >= r.global_threshold)
            self.assertEqual(r.b2, r.score >= r.selected_threshold)
        error = replace(rows[0], assessment=None, evidence=None, b0=None, h=None, error="NO_CONTEXT")
        result = preview_predictions(b, (error,) + rows[1:])
        self.assertEqual(len(result), len(rows))
        self.assertIsNone(result[0].b2)
        self.assertEqual(result[0].error, "NO_CONTEXT")

    def test_score_file_and_policy_match(self):
        b, _ = load_dev()
        rows = tuple(mock_score_rows(b))
        check_score_rows(b, rows, "mock-1")
        self.assertEqual(read_jsonl(DEV / "scores.jsonl"), json.loads(json.dumps([asdict(r) for r in rows])))
        self.assertEqual(json.loads((DEV / "policy.json").read_text()), asdict(DEMO_POLICY))
        for bad in (rows[1:], rows[:-1] + rows[:1], (replace(rows[0], split="test"),) + rows[1:]):
            with self.assertRaises(ValueError):
                check_score_rows(b, bad, "mock-1")


class M4ExecutionTests(unittest.TestCase):
    def test_invalid_and_unavailable_blocked(self):
        for state in (mock_review(replace(BASE, value_wei=0), KNOWN),
                      mock_review(BASE, CASES[-1].context), mock_review(replace(BASE,chain_id=1), KNOWN)):
            w = OneReview(state, CountingAdapter())
            with self.assertRaises(ValueError):
                w.approve(state.review_id)
            self.assertEqual(w.execute_once("invented").outcome, "BLOCKED")
            self.assertEqual(w.adapter.sign_calls, 0)

    def test_cancel_voids_approval(self):
        state = mock_review(BASE, KNOWN)
        w = OneReview(state, CountingAdapter())
        ticket = w.approve(state.review_id)
        w.cancel(state.review_id)
        self.assertEqual(w.execute_once(ticket).outcome, "BLOCKED")
        self.assertEqual((w.adapter.sign_calls, w.adapter.submit_calls), (0, 0))

    def test_verify_needs_full_match_and_explicit_approval(self):
        c = CASES[2]
        s = mock_review(c.draft, c.context)
        w = OneReview(s, CountingAdapter())
        with self.assertRaises(ValueError):
            w.approve(s.review_id)
        self.assertFalse(w.verify(s.review_id, CONTACT))
        self.assertFalse(w.verify(s.review_id, SIMILAR))
        self.assertEqual(w.adapter.sign_calls, 0)
        other = OneReview(s, CountingAdapter())
        self.assertTrue(other.verify(s.review_id, SIMILAR))
        self.assertEqual(other.adapter.sign_calls, 0)
        self.assertEqual(other.execute_once(other.approve(s.review_id)).outcome, "CONFIRMED")

    def test_stale_draft_or_revision(self):
        s = mock_review(BASE, KNOWN)
        for current in (replace(s, draft=replace(BASE, value_wei=1)),
                        replace(s, draft=replace(BASE, recipient=NEW)), replace(s, context_revision="new")):
            w = OneReview(s, CountingAdapter())
            ticket = w.approve(s.review_id)
            w.current = current
            self.assertEqual(w.execute_once(ticket).outcome, "BLOCKED")
            self.assertEqual(w.adapter.sign_calls, 0)

    def test_double_click_and_uncertain_result(self):
        s = mock_review(BASE, KNOWN)
        w = OneReview(s, CountingAdapter(outcome="UNKNOWN"))
        ticket = w.approve(s.review_id)
        first = w.execute_once(ticket)
        self.assertEqual(first.outcome, "UNKNOWN")
        self.assertEqual(w.execute_once(ticket).outcome, "BLOCKED")
        self.assertEqual(w.reconcile(first.execution_id).outcome, "CONFIRMED")
        self.assertEqual((w.adapter.sign_calls, w.adapter.submit_calls), (1,1))
