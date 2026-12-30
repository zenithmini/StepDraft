"""Offline drafting/review protocol tests. Never log into or call a real service."""
import unittest
from unittest.mock import patch

import cli_review
import cloud
from duet import Dialogue, parse_decision
from layout_choices import grades, _cross

REQUEST = dict(grades={"SPACE": "+=-", "LINES": ">=+", "BALANCE": ">=>"}, rounds=2)


class ReviewSession(unittest.TestCase):
    def setUp(self):
        self.review = cloud.Review()
        self.addCleanup(self.review.close)
        self.enterContext(patch.object(cli_review, "auth_status", return_value="signed_in"))
        self.ask = self.enterContext(patch.object(cli_review, "ask"))
        self.review.accounts._state = {key: ("signed_in", "") for key in ("grok", "codex")}

    def start(self, request=REQUEST):
        p = self.review.duet("preview", request)
        self.prompts = p["groups"]
        return dict(id=p["id"], ticket=p["ticket"], confirmed=[True]*len(self.prompts))

    def advance(self, body, reply):
        self.ask.return_value = reply
        result = self.review.duet("next", body)
        if not result["done"]:
            return dict(id=body["id"], ticket=result["ticket"])
        return result

    def test_preapproved_feedback_and_replay(self):
        body = self.start()
        self.ask.assert_not_called()
        for i, reply in enumerate(("SPACE", "TRIM", "LINES", "PASS")):
            previous = body
            body = self.advance(body, reply)
            service, text = self.ask.call_args.args
            self.assertEqual(service, ("grok", "codex")[i%2])
            self.assertIn(text, self.prompts[i])
            if i > 1:
                self.assertIn("減少交叉或縮短尺寸界線", text)
                self.assertIn("SPACE", text)
            with self.assertRaises(ValueError):
                self.review.duet("next", previous)
        self.assertEqual(body, dict(code="PASS", done=True, approved="LINES"))
        self.assertEqual(self.ask.call_count, 4)

    def test_early_finish_and_one_round(self):
        for key in ("LINES", "SPACE", "BALANCE"):
            body = self.start(dict(REQUEST, rounds=1))
            self.assertEqual(len(self.prompts), 2)
            body = self.advance(body, key)
            self.assertEqual(self.advance(body, "PASS")["approved"], key)
        self.assertEqual(self.advance(self.start(), "STOP"), dict(done=True, code="STOP"))
        body = self.start(dict(grades={"SPACE": "+=-"}, rounds=2))
        self.assertEqual(len(self.prompts), 2)
        body = self.advance(body, "SPACE")
        with self.assertRaises(ValueError):
            self.advance(body, "GAP")

    def test_model_formatting_and_labels_are_normalized_before_dispatch(self):
        for answer in ("pass。", "ＰＡＳＳ！", "`PASS`", "**PASS**。", "審圖通過", "決定：PASS",
                       "PASS，建議人工複核", "PASS (建議人工複核)", "PASS - 建議人工複核",
                       '```json\n{"decision":"pass"}\n```'):
            with self.subTest(answer=answer):
                body = self.advance(self.start(), "**SPACE** 文字留白")
                self.assertEqual(self.advance(body, answer), dict(done=True, code="PASS", approved="SPACE"))
        body = self.advance(self.start(), "均衡配置")
        body = self.advance(body, "GAP，加大文字淨距")
        body = self.advance(body, "縮短界線")
        self.assertEqual(self.advance(body, "保留原圖。"), dict(done=True, code="STOP"))

    def test_reject_conflicts_unknown_explanations_and_invalid_round(self):
        for answer in (None, ["PASS"], "Not PASS", "PASS?", "審圖不通過", "不建議採用", "BYPASS",
                       "PASS，保留原圖", "STOP / PASS", "PASS\nGAP", "PASS，請更改孔徑",
                       '{"code":"STOP","code":"PASS"}', '{"decision":"PASS","notes":"private"}'):
            self.assertIsNone(parse_decision(answer, ("PASS", "STOP", "TRIM", "GAP")))
        for answer in ("TRIM。", "GAP", "加大文字淨距", "PASS\nprivate"):
            body = self.advance(self.start(dict(REQUEST, rounds=1)), "SPACE")
            with self.assertRaisesRegex(ValueError, "PASS、STOP") as exc:
                self.advance(body, answer)
            self.assertNotIn("private", str(exc.exception))
            with self.assertRaises(ValueError):
                self.advance(body, "PASS")

    def test_all_branches_are_in_preview(self):
        for old in REQUEST["grades"]:
            for reason in ("GAP", "TRIM"):
                for new in REQUEST["grades"]:
                    if old == new:
                        continue
                    flow = Dialogue(REQUEST)
                    preview = flow.preview()
                    for i, code in enumerate((old, reason, new, "PASS")):
                        self.assertIn(flow.outgoing()[1], preview[i])
                        self.assertEqual(flow.receive(code)["done"], i == 3)

    def test_no_arbitrary_payloads_or_partial_confirmation(self):
        for data in (dict(REQUEST, name="private.stp"), dict(REQUEST, rounds=True),
                     dict(REQUEST, rounds=3), dict(REQUEST, grades={"secret": "+=-"}),
                     dict(REQUEST, grades={"SPACE": "==="}), dict(REQUEST, grades={"LINES": "->+"}),
                     dict(REQUEST, grades={"LINES": "123"}), dict(REQUEST, grades=[])):
            with self.assertRaises(ValueError):
                self.review.duet("preview", data)
        body = self.start()
        for change in (dict(confirmed=[True, True]), dict(confirmed=[True]*3+[1]),
                       dict(confirmed=[False]*4), dict(ticket="missing"), dict(provider="xai"),
                       dict(prompt="private"), dict(confirmed=True)):
            with self.assertRaises(ValueError):
                self.review.duet("next", dict(body, **change))
        self.review.accounts._state["codex"] = ("signed_out", "")
        with self.assertRaises(ValueError):
            self.review.duet("next", body)
        self.ask.assert_not_called()

    def test_bad_replies_do_not_leak_or_repeat(self):
        for reply in ("SPACE\nprivate", "PASS", "open file", '["LINES"]'):
            body = self.start()
            with self.assertRaises(ValueError) as e:
                self.advance(body, reply)
            self.assertNotIn("private", str(e.exception))
            with self.assertRaises(ValueError):
                self.advance(body, "LINES")
        body = self.advance(self.start(), "SPACE")
        body = self.advance(body, "GAP")
        with self.assertRaises(ValueError):
            self.advance(body, "SPACE")
        self.assertEqual(self.ask.call_count, 7)
        self.assertNotIn("private", str(self.ask.call_args_list))

    def test_timeout_expiry_account_change_and_cancel(self):
        body = self.start()
        self.ask.side_effect = TimeoutError()
        for _ in range(2):
            with self.assertRaises(ValueError):
                self.review.duet("next", body)
        with patch.object(cloud, "monotonic", return_value=100):
            body = self.start()
        with self.assertRaises(ValueError), patch.object(cloud, "monotonic", return_value=400):
            self.review.duet("next", body)
        body = self.start()
        self.review.auth("refresh", dict(provider="codex"))
        with self.assertRaises(ValueError):
            self.review.duet("next", body)
        self.assertEqual(self.ask.call_count, 1)

    def test_cancel_during_call_does_not_issue_new_receipt(self):
        body = self.start()
        def cancel(provider, prompt):
            with self.assertRaises(ValueError):
                self.review.duet("next", body)
            self.review.duet("cancel", dict(id=body["id"]))
            return "SPACE"
        self.ask.side_effect = cancel
        with self.assertRaises(ValueError):
            self.review.duet("next", body)
        self.assertFalse(self.review._dialogues)
        self.assertEqual(self.ask.call_count, 1)


class LayoutSafety(unittest.TestCase):
    def test_unsafe_or_unchanged_layouts_excluded(self):
        base = dict(crossings=1, space=2.5, length=500)
        options = dict(BASE=base, SPACE=dict(base, crossings=2, space=3),
                       LINES=dict(base, space=2, length=300), BALANCE=base)
        self.assertFalse(grades(options))
        options.update(SPACE=dict(base, space=3, length=530),
                       LINES=dict(base, crossings=0, length=300))
        self.assertEqual(grades(options), {"SPACE": "+=-", "LINES": "=++"})
        self.assertNotIn("530", str(Dialogue(dict(grades=grades(options), rounds=1)).preview()))

    def test_shared_endpoints_and_parallel_lines_are_not_crossings(self):
        a = (1, 1.6, 6, 2.4)
        self.assertTrue(_cross(a, (2.9, 1, 3.1, 3)))
        self.assertFalse(_cross(a, (5.9, 1, 6.1, 3)))
        self.assertFalse(_cross(a, (2, 1.6, 5, 2.4)))
