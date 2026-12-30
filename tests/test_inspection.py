"""No network or CAD dependencies required for the inspection state machine."""
import base64
import json
import unittest
from unittest.mock import patch

import cloud
import inspection


def finding(kind="DIM", target="P01", detail="槽深應與模型核對"):
    return dict(kind=kind, target=target, detail=detail)


class InspectionProtocol(unittest.TestCase):
    def setUp(self):
        self.review = cloud.Review()
        self.addCleanup(self.review.close)
        self.review.accounts._state = {"codex": ("verified", ""), "grok": ("signed_in", "")}
        self.ask = self.enterContext(patch.object(self.review.accounts, "review"))
        self.context = dict(images=(b"first", b"top", b"bottom"), targets={"P01", "H03", "F01", "ALL"},
                            grades={"LINES": "==+"}, audit={"facts": {"size": [120, 80, 18]}, "findings": []})
        self.jobs = {"private-ticket": dict(demo=True, inspection=self.context)}
        self.flow = self.review.inspections
        self.preview = self.send("preview", source="private-ticket")
        self.receipt = {k: self.preview[k] for k in ("ticket", "id")}

    def send(self, operation, **data):
        return self.flow.handle(operation, data, self.jobs)

    def check(self, answer, redraw=True):
        self.ask.return_value = answer
        return self.send("check", **self.receipt, confirmed=True, redraw=redraw)

    def test_receipts_constrain_all_three_steps(self):
        self.ask.assert_not_called()
        issues = [finding(detail="不要轉傳這句話"), finding("GRIND", "F01"), finding("HOLE", "H03")]
        result = self.check('```json\n'+json.dumps(dict(decision="REDRAW", findings=issues))+'\n```')
        self.assertEqual(result["findings"], issues)
        images = tuple(base64.b64decode(url.split(",")[1]) for url in self.preview["images"])
        self.ask.assert_called_once_with("codex", self.preview["prompt"], images=images)
        self.assertNotIn("private-ticket", self.preview["prompt"])
        with self.assertRaises(ValueError):
            self.send("check", **self.receipt, confirmed=True, redraw=True)
        with self.assertRaises(ValueError):
            self.send("plan", **self.receipt)
        self.ask.return_value = '{"layout":"LINES","actions":["GRIND","HOLE","DIM"]}'
        pending = self.send("plan", id=self.receipt["id"], ticket=result["ticket"])
        self.assertEqual(self.ask.call_count, 2)
        self.assertEqual(self.ask.call_args.args[0], "grok")
        self.assertFalse(self.ask.call_args.kwargs)
        prompt = self.ask.call_args.args[1]
        self.assertIn("F01", prompt)
        self.assertNotIn("不要轉傳", prompt)
        self.assertNotIn("120", prompt)
        token = self.receipt["id"]+"."+pending["ticket"]
        plan, source = self.flow.take(token, self.jobs)
        self.assertIs(source, self.context)
        self.assertEqual(plan, dict(layout="LINES", actions=["GRIND","HOLE","DIM"], targets=["P01","F01","H03"],
                                    focus={"DIM":["P01"], "HOLE":["H03"], "GRIND":["F01"]}))
        with self.assertRaises(ValueError):
            self.flow.take(token, self.jobs)

    def test_explicit_consent_exact_payload_and_no_other_service(self):
        for extra in ({"confirmed": False}, {"redraw": 1}, {"images": []}, {"prompt": "arbitrary"}):
            with self.assertRaises(ValueError):
                self.send("check", **{**self.receipt, "confirmed": True, "redraw": False, **extra})
        with self.assertRaises(ValueError):
            self.send("preview", source="private-ticket", image="local.png")
        self.ask.assert_not_called()
        self.review.accounts._state.pop("grok")
        result = self.check(json.dumps(dict(decision="REDRAW", findings=[finding()])), redraw=False)
        self.assertNotIn("ticket", result)
        self.assertFalse(self.flow.pending)
        self.ask.assert_called_once()

    def test_cancel_and_auth_change_invalidate_during_review(self):
        def cancel(*args, **kwargs):
            self.send("cancel", id=self.receipt["id"])
            return "PASS。"
        self.ask.side_effect = cancel
        with self.assertRaises(ValueError):
            self.check(None)
        self.assertFalse(self.flow.pending)
        self.assertFalse(self.review.lock.locked())
        self.send("preview", source="private-ticket")
        with patch.object(self.review.accounts, "action"):
            self.review.auth("refresh", {"provider":"codex"})
        self.assertFalse(self.flow.pending)

    def test_expired_edited_or_evicted_context_cannot_be_used(self):
        with patch.object(inspection, "monotonic", return_value=1e20):
            with self.assertRaises(ValueError):
                self.check("PASS")
        self.jobs["private-ticket"].update(demo=False, key="a"*64, revision=4)
        with patch.object(inspection.store, "load", return_value=dict(revision=5)):
            with self.assertRaisesRegex(ValueError, "變更"):
                self.check("PASS")
        self.jobs.clear()
        with self.assertRaises(ValueError):
            self.send("preview", source="private-ticket")
        self.ask.assert_not_called()

    def test_approval_and_ambiguous_outputs(self):
        for good in ('PASS。', '審圖通過', '{"decision":"pass","findings":[]}', '**PASS**'):
            self.assertEqual(inspection.interpret(good, self.context)["decision"], "PASS")
        for bad in ("PASS and STOP", "not PASS", '{"decision":"STOP","decision":"PASS"}',
                    '{"decision":"PASS","command":"upload"}', '{"decision":"REDRAW","findings":[]}',
                    json.dumps(dict(decision="REDRAW", findings=[finding(target="F99")])),
                    json.dumps(dict(decision="REDRAW", findings=[finding(kind="CMD")]))):
            with self.assertRaises(ValueError):
                inspection.interpret(bad, self.context)
        self.context["audit"]["findings"].append(dict(finding(), level="error"))
        self.assertEqual(self.check("PASS")["decision"], "STOP")
        self.assertEqual(self.ask.call_count, 1)
        self.assertFalse(self.flow.pending)

    def test_no_invented_actions_or_dimensions(self):
        decision = dict(actions=["DIM"], targets=["P01"])
        for bad in ('{"layout":"BASE","actions":["HOLE"]}', '{"layout":"LINES","actions":[]}',
                    '{"layout":"LINES","actions":["DIM"],"diameter":3}', "SPACE", "STOP or LINES"):
            with self.assertRaises(ValueError):
                inspection.plan(bad, decision, self.context)
        self.assertIsNone(inspection.plan("STOP", decision, self.context))

    def test_timeout_does_not_resend(self):
        self.ask.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.check(None)
        with self.assertRaises(ValueError):
            self.check("PASS")
        self.assertFalse(self.review.lock.locked())
        self.ask.assert_called_once()

    def test_missing_offsets_and_partial_coverage_prevent_false_pass(self):
        self.context["audit"]["findings"] = [dict(finding(), level="check", missing=True)]
        self.assertEqual(inspection.interpret("PASS", self.context)["decision"], "STOP")
        decision = inspection.interpret(json.dumps(dict(
            decision="REDRAW", findings=[finding("HOLE", "H03")])), self.context)
        self.assertEqual(decision["actions"], ["HOLE", "DIM"])
        self.context["audit"].update(findings=[], facts={"omitted": {"findings": 2}})
        self.assertEqual(inspection.interpret("PASS", self.context)["decision"], "STOP")

    def test_next_redraw_keeps_prior_categories_and_targets_locally(self):
        self.context["prior"] = dict(actions=["DIM","GRIND"], targets=["P01","F01"],
                                     focus={"DIM":["P01"], "GRIND":["F01"]})
        decision = dict(actions=["HOLE","DIM"], targets=["H03"], decision="REDRAW",
                        focus={"HOLE":["H03"], "DIM":[]})
        proposal = inspection.plan("LINES", decision, self.context)
        self.assertEqual(proposal["actions"], ["HOLE","DIM","GRIND"])
        self.assertEqual(proposal["targets"], ["H03","P01","F01"])
        self.assertEqual(proposal["focus"], {"DIM":["P01"],"GRIND":["F01"],"HOLE":["H03"]})
        self.assertNotIn("F01", inspection.grok_prompt(self.context["grades"], decision))

    def test_recheck_cannot_revert_filled_in_dimensions_or_change_model(self):
        import app
        query = "mode=standard&size=0&review=part&layout=BASE"
        previous = dict(fingerprint="original", placed={0, 1})
        current = dict(fingerprint="original", placed={0}, audit=dict(findings=[]))
        approved = (dict(layout="BASE", actions=["DIM"]), previous)
        data = dict(layout="BASE", redraw=dict(actions=["DIM"]), _review=dict(inspection=current))
        with patch.object(app, "process", return_value=data):
            with self.assertRaisesRegex(ValueError, "移除原有尺寸"):
                app.framed_drawing(query, b"-", approved=approved)
            current.update(placed={0, 1, 2}, fingerprint="other")
            with self.assertRaisesRegex(ValueError, "已變更"):
                app.framed_drawing(query, b"-", approved=approved)
            current.update(fingerprint="original", audit={"findings":[dict(finding(), level="error")]})
            with self.assertRaisesRegex(ValueError, "重畫後仍有"):
                app.framed_drawing(query, b"-", approved=approved)
