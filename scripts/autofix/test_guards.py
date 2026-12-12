import unittest
from unittest.mock import patch
import os
import incident
from gateway import clean_request, check_rates, Ledger, MODEL, CAP
from policy import protected, actors_for, ADMIN
import json
from verify_results import verify


class Safety(unittest.TestCase):
    def test_receipt_queues_behind_the_final_stream(self):
        from http.client import HTTPConnection
        from http.server import HTTPServer
        from threading import Event, Thread
        from gateway import Gateway

        ledger = Ledger()
        ledger.reconcile(ledger.reserve(b'first'), {'cost': '0.001'})
        started, finish = Event(), Event()

        class Delayed(Gateway):
            def do_POST(self):
                if self.path != '/fixture':
                    return super().do_POST()
                ledger.reserve(b'second')
                started.set()
                finish.wait(5)  # Stream ends with no confirmed usage.
                self.send_response(200)
                self.end_headers()

        with HTTPServer(('127.0.0.1', 0), Delayed) as server:
            server.ledger = ledger
            thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            stream = HTTPConnection(*server.server_address, timeout=3)
            receipt = HTTPConnection(*server.server_address, timeout=3)
            try:
                stream.request('POST', '/fixture', b'')
                self.assertTrue(started.wait(2))
                receipt.request('POST', '/seal', b'')
                finish.set()
                self.assertEqual(stream.getresponse().status, 200)
                self.assertEqual(receipt.getresponse().status, 409)
                self.assertTrue(ledger.closed)
            finally:
                finish.set()
                stream.close()
                receipt.close()
                server.shutdown()
                thread.join(2)

    def test_final_receipt_requires_every_request_and_closes_the_ledger(self):
        empty = Ledger()
        with self.assertRaises(ValueError):
            empty.seal()
        for last in ('pending', 'missing', 'confirmed'):
            ledger = Ledger()
            ledger.reconcile(ledger.reserve(b'first'), {'cost': '0.001'})
            reserve = ledger.reserve(b'second')
            if last == 'missing':
                with self.assertRaises(ValueError):
                    ledger.reconcile(reserve, {'cost': None})
            if last == 'confirmed':
                ledger.reconcile(reserve, {'cost': '0.001'})
                self.assertEqual(ledger.seal(), 'requests=2 remaining_microdollars=498000')
            else:
                with self.assertRaises(ValueError):
                    ledger.seal()
            with self.assertRaises(ValueError):
                ledger.reserve(b'late')

    def test_incremental_tools_are_flattened_and_limited_to_local_execution(self):
        shell = dict(type="function", name="exec_command", parameters={"type": "object"})
        custom = dict(type="custom", name="exec", description="local execution")
        for tool in (shell, custom):
            group = dict(type="namespace", name="functions", tools=[tool, dict(type="function", name="request_user_input")])
            other = dict(type="namespace", name="collaboration", tools=[dict(type="function", name="spawn_agent")])
            item = dict(type="additional_tools", tools=[group, other])
            message = dict(type="message", role="user", content="fixture")
            request = dict(model=MODEL, stream=True, input=[item, message])
            safe = json.loads(clean_request(request))
            self.assertEqual(safe["input"], [message])
            self.assertEqual(safe["tools"], [tool])
            for invalid in ([other], [dict(type="web_search")],
                            [dict(group, tools=[dict(type="web_search", name="exec_command")])]):
                with self.assertRaises(ValueError):
                    clean_request(dict(request, input=[dict(item, tools=invalid), message]))
            with self.assertRaises(ValueError):
                clean_request(dict(request, input=[item]))

    def test_sandbox_never_exempts_ci_or_automation(self):
        review = dict(id=28773268, enforcement="active", bypass_actors=[ADMIN], rules=[dict(type="update"),
            dict(type="pull_request", parameters=dict(required_approving_review_count=1,
                dismiss_stale_reviews_on_push=True, require_last_push_approval=True, require_code_owner_review=True))])
        required = [dict(context="regression", integration_id=15368),
                    dict(context="GitGuardian Security Checks", integration_id=46505)]
        ci = dict(id=29358384, enforcement="active", bypass_actors=[], rules=[
            dict(type="required_status_checks", parameters=dict(strict_required_status_checks_policy=True,
                required_status_checks=required))])
        effective = [dict(ruleset_id=item["id"]) for item in [review, ci]]
        self.assertTrue(protected(effective, [review, ci], True))
        self.assertFalse(protected(effective, [review], True))
        self.assertFalse(protected(effective, [review, dict(ci, bypass_actors=[ADMIN])], True))
        for extra in (dict(actor_type="Integration"), dict(ADMIN, bypass_mode="always")):
            self.assertFalse(protected(effective, [dict(review, bypass_actors=[extra]), ci], True))
        required.pop()
        self.assertFalse(protected(effective, [review, ci], True))

    def test_hidden_bypasses_require_exact_owner_reviewed_revision(self):
        item = dict(id=28836833, updated_at="2026-12-12T04:08:54.853+03:00")
        self.assertEqual(actors_for(item), [ADMIN])
        self.assertIsNone(actors_for(dict(item, updated_at="2026-12-12T04:08:54.854+03:00")))
        self.assertIsNone(actors_for(dict(item, id=999)))
        self.assertEqual(actors_for(dict(item, bypass_actors=[])), [])

    def test_rates(self):
        rates = dict(prompt="0.000002", completion="0.00001")
        check_rates([dict(id=MODEL, pricing=rates)])
        for change in (dict(prompt="0.02"), dict(request="1"), dict(overrides=[dict(min_prompt_tokens=10)])):
            with self.assertRaises(ValueError):
                check_rates([dict(id=MODEL, pricing=dict(rates, **change))])
        with self.assertRaises(ValueError):
            check_rates([])

    def test_policy(self):
        admin = dict(actor_id=5, actor_type="RepositoryRole", bypass_mode="pull_request")
        review = dict(id=1, enforcement="active", bypass_actors=[admin], rules=[dict(type="update"),
            dict(type="pull_request", parameters=dict(required_approving_review_count=1, dismiss_stale_reviews_on_push=True))])
        ci = dict(id=2, enforcement="active", bypass_actors=[], rules=[dict(type="required_status_checks",
            parameters=dict(required_status_checks=[dict(context="quality", integration_id=15368)]))])
        effective = [dict(ruleset_id=1), dict(ruleset_id=2)]
        self.assertTrue(protected(effective, [review, ci]))
        for change in (dict(enforcement="disabled"), dict(bypass_actors=None), dict(rules=review["rules"][1:]),
                       dict(bypass_actors=[admin, dict(actor_type="Integration")])):
            self.assertFalse(protected(effective, [dict(review, **change), ci]))
        self.assertFalse(protected(effective, [review]))
        self.assertFalse(protected(effective, [review, dict(ci, bypass_actors=[admin])]))

    def test_gateway(self):
        request = dict(model=MODEL, stream=True, input=[dict(role="user", content="fixture")])
        body = clean_request(dict(request, provider={"allow_fallbacks": True}, max_output_tokens=999999))
        self.assertFalse(json.loads(body)["provider"]["allow_fallbacks"])
        self.assertEqual(json.loads(body)["max_output_tokens"], 4096)
        for change in (dict(model="other"), dict(tools=[dict(type="web_search")]),
                       dict(input=[dict(content=[dict(type="input_image")])])):
            with self.assertRaises(ValueError):
                clean_request(dict(request, **change))
        ledger = Ledger()
        reserve = ledger.reserve(body)
        self.assertEqual(ledger.remaining, CAP - reserve)
        ledger.reconcile(reserve, {"cost": "0.0123451"})
        self.assertEqual(ledger.remaining, CAP - 12346)
        ledger.reserve(b"x"*100000)
        with self.assertRaises(ValueError):
            ledger.reserve(b"x"*100000)
        ledger = Ledger()
        for _ in range(12):
            ledger.reconcile(ledger.reserve(body), {"cost": "0.0001"})
        with self.assertRaises(ValueError):
            ledger.reserve(body)

    def test_monthly_reservations(self):
        with patch.object(incident, "refs", return_value=[[dict(ref=str(i)) for i in range(10)]]), \
                patch.object(incident, "write_ref") as write:
            self.assertFalse(incident.reserve_month("owner/repo"))
            write.assert_not_called()

    def test_neutral_abstentions(self):
        pages = [[dict(ref=f"refs/tags/autofix-result/{i}-1-neutral") for i in range(3)]]
        self.assertEqual(incident.consecutive_failures(pages, 0), 0)

    def test_underfunded(self):
        for balance in (0.49, 6, float("inf"), float("nan")):
            self.assertNotEqual(incident.budget_status(dict(limit=5, limit_reset="monthly",
                include_byok_in_limit=True, limit_remaining=balance)), "ready")

    def test_unrelated_test(self):
        case = dict(fullName="button is blue", status="failed", failureMessages=["AssertionError: wrong color"])
        with self.assertRaises(ValueError):
            verify([case], [dict(case, status="passed")], "optimize")

    def test_diagnosis_only(self):
        with patch.dict(os.environ, ISSUE="12", SIGNAL="user-credits", KIND="Error", RELEASE="a"*40,
                        AUTOFIX_ENABLED="true", GITHUB_REPOSITORY="owner/repo"), \
                patch.object(incident, "gh", side_effect=AssertionError("unexpected GitHub access")), \
                patch.object(incident, "decision") as decision:
            incident.claim()
            decision.assert_called_once_with("diagnosis_only")
