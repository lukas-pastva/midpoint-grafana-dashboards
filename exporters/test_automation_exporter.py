"""Tests of automation_exporter.py against a made-up API that answers like Ascender 25.7 does.

    python3 -m unittest discover -s exporters -v
"""
import http.server
import json
import threading
import unittest
import urllib.parse
import urllib.request

import automation_exporter as exporter


class FakeAscender:
    """Templates and their runs; answers the few calls the exporter makes."""

    def __init__(self):
        self.templates = {"job_templates": [], "workflow_job_templates": []}
        self.runs = {"jobs": [], "workflow_jobs": []}       # dicts: template, status
        self.approvals = []                                 # dicts: status, created
        self.seen, self.tokens, self.broken = [], [], False
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.seen.append(self.path)
                owner.tokens.append(self.headers.get("Authorization"))
                url = urllib.parse.urlparse(self.path)
                query = {name: values[0] for name, values in urllib.parse.parse_qs(url.query).items()}
                what = url.path.strip("/").split("/")[-1]
                if owner.broken:
                    return self.answer(500, {"detail": "down"})
                if what == "ping":
                    return self.answer(200, {"version": "25.7.3", "ha": False})
                if self.headers.get("Authorization") != "Bearer secret":
                    return self.answer(401, {"detail": "Authentication credentials were not provided."})
                if what in owner.templates:
                    return self.answer(200, owner.page(owner.templates[what], query, self.path))
                if what in owner.runs:
                    found = owner.runs[what]
                    for name in ("job_template", "workflow_job_template"):
                        if name in query:
                            found = [run for run in found if str(run["template"]) == query[name]]
                    if "status" in query:
                        found = [run for run in found if run["status"] == query["status"]]
                    if "status__in" in query:
                        found = [run for run in found if run["status"] in query["status__in"].split(",")]
                    return self.answer(200, owner.page(found, query, self.path))
                if what == "workflow_approvals":
                    found = sorted((a for a in owner.approvals if a["status"] == query.get("status", a["status"])), key=lambda a: a["created"])
                    return self.answer(200, owner.page(found, query, self.path))
                self.answer(404, {"detail": "Not found."})

            def answer(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *arguments):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def page(self, items, query, path):
        size, number = int(query.get("page_size", 25)), int(query.get("page", 1))
        chunk = items[(number - 1) * size:number * size]
        following = None
        if number * size < len(items):
            following = path + ("&" if "?" in path else "?") + "page=%d" % (number + 1) if "page=" not in path else path.replace("page=%d" % number, "page=%d" % (number + 1))
        return {"count": len(items), "next": following, "previous": None, "results": chunk}

    def template(self, kind, ident, name, last_run=None, failed=False):
        self.templates[kind].append({"id": ident, "name": name, "last_job_run": last_run, "last_job_failed": failed,
                                     "status": "failed" if failed else ("successful" if last_run else "never updated")})

    def run(self, kind, template, status, times=1):
        self.runs[kind] += [{"template": template, "status": status}] * times

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def value(text, name, **labels):
    """The value of one series in the text of /metrics, or None."""
    for line in text.splitlines():
        if line.startswith("#") or not line.startswith(name):
            continue
        head, number = line.rsplit(" ", 1)
        if head.split("{")[0] != name:
            continue
        if all('%s="%s"' % pair in head for pair in labels.items()):
            return float(number)
    return None


class ExporterTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAscender()
        self.addCleanup(self.fake.close)
        self.fake.template("job_templates", 7, "midPoint disk: report", "2026-12-29T08:24:43.062118Z")
        self.fake.template("job_templates", 9, "midPoint disk: free audit", "2026-12-29T06:21:47.213158Z", failed=True)
        self.fake.template("job_templates", 14, "never ran")
        self.fake.template("workflow_job_templates", 10, 'free "logs", with approval', "2026-12-29T08:56:39.958841Z")
        self.fake.run("jobs", 7, "successful", 4)
        self.fake.run("jobs", 9, "successful", 1)
        self.fake.run("jobs", 9, "failed", 2)
        self.fake.run("workflow_jobs", 10, "successful", 2)
        self.fake.run("workflow_jobs", 10, "canceled", 1)
        self.api = exporter.Api(self.fake.url, "secret")
        self.collector = exporter.Collector(self.api, recount_every=0)
        self.exporter = exporter.Exporter(self.collector)

    def text(self):
        self.exporter.once()
        return self.exporter.text

    def test_runs_by_template_and_how_they_ended(self):
        text = self.text()
        self.assertEqual(value(text, "automation_runs", kind="playbook", template="midPoint disk: report", status="successful"), 4)
        self.assertEqual(value(text, "automation_runs", kind="playbook", template="midPoint disk: free audit", status="failed"), 2)
        self.assertEqual(value(text, "automation_runs", kind="workflow", status="canceled"), 1)
        self.assertEqual(value(text, "automation_up"), 1)
        self.assertEqual(value(text, "automation_info", version="25.7.3"), 1)

    def test_what_never_happened_is_a_zero_not_a_gap(self):
        # the dashboard counts growth: a series has to be there before its first run
        text = self.text()
        self.assertEqual(value(text, "automation_runs", template="never ran", status="successful"), 0)
        self.assertEqual(value(text, "automation_runs", template="midPoint disk: report", status="error"), 0)
        self.assertIsNone(value(text, "automation_template_last_run_timestamp_seconds", template="never ran"))

    def test_last_run(self):
        text = self.text()
        self.assertAlmostEqual(value(text, "automation_template_last_run_timestamp_seconds", template="midPoint disk: report"), 1798532683.062, places=2)
        self.assertEqual(value(text, "automation_template_last_run_failed", template="midPoint disk: report"), 0)
        self.assertEqual(value(text, "automation_template_last_run_failed", template="midPoint disk: free audit"), 1)

    def test_a_name_with_quotes_stays_one_label(self):
        self.assertIn('template="free \\"logs\\", with approval"', self.text())

    def test_running_and_waiting_for_approval(self):
        text = self.text()
        self.assertEqual(value(text, "automation_active_runs", kind="playbook"), 0)
        self.assertEqual(value(text, "automation_approvals_pending"), 0)
        self.assertIsNone(value(text, "automation_approval_oldest_pending_timestamp_seconds"))
        self.fake.run("jobs", 7, "running")
        self.fake.run("workflow_jobs", 10, "running")
        self.fake.approvals += [{"status": "pending", "created": "2026-12-29T09:00:00Z"}, {"status": "pending", "created": "2026-12-29T08:00:00Z"},
                                {"status": "successful", "created": "2026-12-29T07:00:00Z"}]
        text = self.text()
        self.assertEqual(value(text, "automation_active_runs", kind="playbook"), 1)
        self.assertEqual(value(text, "automation_active_runs", kind="workflow"), 1)
        self.assertEqual(value(text, "automation_approvals_pending"), 2)
        self.assertEqual(value(text, "automation_approval_oldest_pending_timestamp_seconds"), 1798531200)

    def test_a_template_is_counted_again_only_after_it_ran(self):
        self.text()
        asked = lambda: sum(1 for path in self.fake.seen if "_template=" in path and "&status=" in path)
        first = asked()
        self.assertEqual(first, 4 * 4)                     # four templates, four ways to end
        self.text()
        self.assertEqual(asked(), first)                   # nothing ran: no template counted again
        self.fake.run("jobs", 7, "successful")
        self.fake.templates["job_templates"][0]["last_job_run"] = "2026-12-29T10:00:00Z"
        text = self.text()
        self.assertEqual(asked(), first + 4)               # only the one that ran
        self.assertEqual(value(text, "automation_runs", template="midPoint disk: report", status="successful"), 5)

    def test_every_template_is_counted_again_now_and_then(self):
        self.collector.recount_every = 2
        self.text()
        self.fake.runs["jobs"] = [run for run in self.fake.runs["jobs"] if run["template"] != 7]     # old jobs cleaned up
        text = self.text()                                 # second reading: counted again although no template ran
        self.assertEqual(value(text, "automation_runs", template="midPoint disk: report", status="successful"), 0)

    def test_two_templates_of_one_name_are_added_up(self):
        self.fake.template("job_templates", 20, "midPoint disk: report", "2026-12-29T09:24:43Z", failed=True)
        self.fake.run("jobs", 20, "successful", 3)
        text = self.text()
        self.assertEqual(value(text, "automation_runs", template="midPoint disk: report", status="successful"), 7)
        self.assertEqual(text.count('automation_runs{kind="playbook",template="midPoint disk: report",status="successful"}'), 1)
        self.assertEqual(value(text, "automation_template_last_run_failed", template="midPoint disk: report"), 1)   # the later of the two

    def test_a_deleted_template_goes_away(self):
        self.text()
        del self.fake.templates["job_templates"][1]
        self.assertIsNone(value(self.text(), "automation_runs", template="midPoint disk: free audit", status="failed"))

    def test_lists_longer_than_a_page(self):
        for number in range(100, 100 + 450):
            self.fake.template("job_templates", number, "template %d" % number)
        text = self.text()
        self.assertEqual(value(text, "automation_runs", template="template 549", status="successful"), 0)

    def test_api_down_keeps_the_counts_and_says_so(self):
        self.text()
        self.fake.broken = True
        problem = self.exporter.once()
        text = self.exporter.text
        self.assertIsNotNone(problem)
        self.assertEqual(value(text, "automation_up"), 0)
        self.assertEqual(value(text, "automation_runs", template="midPoint disk: report", status="successful"), 4)
        self.assertIsNone(value(text, "automation_approvals_pending"))       # what is true right now is not known
        self.fake.broken = False
        self.assertEqual(value(self.text(), "automation_up"), 1)

    def test_after_a_failed_reading_the_next_one_comes_sooner(self):
        self.assertEqual(self.exporter.pause(None), 60)
        self.assertEqual(self.exporter.pause(RuntimeError("refused")), 15)
        self.assertEqual(exporter.Exporter(self.collector, interval=5).pause(RuntimeError("refused")), 5)

    def test_a_refused_token_is_down_not_zero_runs(self):
        refused = exporter.Exporter(exporter.Collector(exporter.Api(self.fake.url, "wrong")))
        refused.once()
        self.assertEqual(value(refused.text, "automation_up"), 0)
        self.assertIsNone(value(refused.text, "automation_runs", template="midPoint disk: report", status="successful"))

    def test_the_token_goes_in_the_header_and_nothing_is_written(self):
        self.text()
        self.assertTrue(all(token == "Bearer secret" for token in self.fake.tokens))
        self.assertTrue(all("secret" not in path for path in self.fake.seen))

    def test_metrics_over_http(self):
        self.exporter.once()
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self.exporter.handler())
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with urllib.request.urlopen(base + "/metrics") as answer:
            self.assertIn("text/plain", answer.headers["Content-Type"])
            self.assertIn("automation_up 1", answer.read().decode())
        with urllib.request.urlopen(base + "/healthz") as answer:
            self.assertEqual(answer.status, 200)


if __name__ == "__main__":
    unittest.main()
