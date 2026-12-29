#!/usr/bin/env python3
"""Prometheus exporter for the runs of Ascender or AWX: how many times each playbook and each
workflow ran and how it ended, what runs now, what waits for a person's approval.

Ascender and AWX have /api/v2/metrics of their own. It counts project updates and approvals
together with playbooks and knows no template, so "37 successful" there can be 14 playbooks. This
script asks the API the questions the row "Automation" of the dashboard midPoint / Home needs
answered. It reads and never writes: give it the token of a system auditor, with the scope read.

    AUTOMATION_URL=https://ascender.example.com AUTOMATION_TOKEN=... python3 automation_exporter.py

  AUTOMATION_URL          base URL of Ascender or AWX (required)
  AUTOMATION_TOKEN        OAuth2 token of a user who may read templates, jobs and approvals
  AUTOMATION_TOKEN_FILE   a file that holds the token, instead of the variable
  AUTOMATION_INTERVAL     seconds between two readings (default 60)
  AUTOMATION_LISTEN       where to serve /metrics (default :9741)
  AUTOMATION_INSECURE     1: do not verify the TLS certificate
  AUTOMATION_RECOUNT      count every template again every this many readings (default 60)

Python 3.9 or newer, standard library only.

A reading costs six requests (two for the lists of templates, three for what is running or
waiting, one for the version) and four per template that has run since the last reading: the
counts of a template are asked for again only when its last run changed. They are what the database holds, so they drop when old
jobs are cleaned up; the dashboard adds up the growth and ignores the drops.
"""
import datetime
import http.server
import json
import os
import signal
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

STATUSES = ("successful", "failed", "error", "canceled")
# kind: (list of templates, list of runs, the filter that picks the runs of one template)
KINDS = {"playbook": ("job_templates", "jobs", "job_template"),
         "workflow": ("workflow_job_templates", "workflow_jobs", "workflow_job_template")}


class Api:
    def __init__(self, base, token, insecure=False, timeout=30):
        self.base, self.token, self.timeout = base.rstrip("/"), token, timeout
        self.context = ssl._create_unverified_context() if insecure else None
        self.requests = 0

    def get(self, path):
        url = path if path.startswith("http") else self.base + (path if path.startswith("/api/") else "/api/v2/" + path)
        headers = {"Accept": "application/json"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        self.requests += 1
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.timeout, context=self.context) as answer:
                return json.load(answer)
        except urllib.error.HTTPError as refused:
            refused.close()
            # the path without its query: enough to tell which call it was
            raise RuntimeError("HTTP %d for %s" % (refused.code, urllib.parse.urlparse(url).path)) from None

    def all(self, path):
        """Every result of a list, page after page."""
        while path:
            page = self.get(path)
            yield from page.get("results", [])
            path = page.get("next")

    def count(self, path):
        return self.get(path + ("&" if "?" in path else "?") + "page_size=1")["count"]


def seconds(stamp):
    """2026-12-29T08:24:43.062118Z -> seconds since 1970, or None."""
    if not stamp:
        return None
    return datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def label(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Collector:
    def __init__(self, api, recount_every=60):
        self.api, self.recount_every = api, recount_every
        self.counts = {}      # (kind, id of the template) -> {status: runs}
        self.last_run = {}    # (kind, id of the template) -> what its last run looked like when it was counted
        self.readings = 0
        self.runs = []        # lines about templates from the last reading that worked

    def read(self):
        """One reading. Returns the lines of /metrics about what the API said."""
        self.readings += 1
        again = self.recount_every and self.readings % self.recount_every == 0
        totals, last, failed, present = {}, {}, {}, set()
        for kind, (templates, runs, by_template) in KINDS.items():
            for template in self.api.all("%s/?page_size=200&order_by=id" % templates):
                key, name = (kind, template["id"]), template["name"]
                present.add(key)
                looks = (template.get("last_job_run"), template.get("status"))
                if again or key not in self.counts or self.last_run.get(key) != looks:
                    self.counts[key] = {status: self.api.count("%s/?%s=%s&status=%s" % (runs, by_template, template["id"], status))
                                        for status in STATUSES}
                    self.last_run[key] = looks
                # two templates may share a name, in two organizations: their runs are added up
                for status, number in self.counts[key].items():
                    totals[(kind, name, status)] = totals.get((kind, name, status), 0) + number
                ran = seconds(template.get("last_job_run"))
                if ran is not None and ran >= last.get((kind, name), 0):
                    last[(kind, name)] = ran
                    failed[(kind, name)] = 1 if template.get("last_job_failed") else 0
        for key in set(self.counts) - present:     # a template that was deleted
            del self.counts[key]
            self.last_run.pop(key, None)

        lines = ["# HELP automation_runs Runs of a playbook or a workflow that ended this way, as the database holds them. It drops when old jobs are cleaned up.",
                 "# TYPE automation_runs gauge"]
        lines += ['automation_runs{kind="%s",template="%s",status="%s"} %d' % (kind, label(name), status, number)
                  for (kind, name, status), number in sorted(totals.items())]
        lines += ["# HELP automation_template_last_run_timestamp_seconds When the last run of a playbook or a workflow ended.",
                  "# TYPE automation_template_last_run_timestamp_seconds gauge"]
        lines += ['automation_template_last_run_timestamp_seconds{kind="%s",template="%s"} %.3f' % (kind, label(name), stamp)
                  for (kind, name), stamp in sorted(last.items())]
        lines += ["# HELP automation_template_last_run_failed 1 when the last run of a playbook or a workflow failed.",
                  "# TYPE automation_template_last_run_failed gauge"]
        lines += ['automation_template_last_run_failed{kind="%s",template="%s"} %d' % (kind, label(name), value)
                  for (kind, name), value in sorted(failed.items())]
        self.runs = lines

        now = ["# HELP automation_active_runs Runs that are running or waiting for their turn.",
               "# TYPE automation_active_runs gauge"]
        for kind, (_, runs, _) in KINDS.items():
            now.append('automation_active_runs{kind="%s"} %d' % (kind, self.api.count("%s/?status__in=pending,waiting,running" % runs)))
        waiting = self.api.get("workflow_approvals/?status=pending&order_by=created&page_size=1")
        now += ["# HELP automation_approvals_pending Approvals a person has to give or deny before a workflow goes on.",
                "# TYPE automation_approvals_pending gauge",
                "automation_approvals_pending %d" % waiting["count"]]
        if waiting["count"] and waiting.get("results"):
            now += ["# HELP automation_approval_oldest_pending_timestamp_seconds Since when the oldest of them has been waiting.",
                    "# TYPE automation_approval_oldest_pending_timestamp_seconds gauge",
                    "automation_approval_oldest_pending_timestamp_seconds %.3f" % seconds(waiting["results"][0]["created"])]
        version = self.api.get("/api/v2/ping/").get("version", "")
        now += ["# HELP automation_info Version of Ascender or AWX.", "# TYPE automation_info gauge",
                'automation_info{version="%s"} 1' % label(version)]
        return lines + now


class Exporter:
    """Reads on its own clock, not when scraped: a scrape gets the last reading at once."""

    def __init__(self, collector, interval=60):
        self.collector, self.interval = collector, interval
        self.text, self.lock = "automation_up 0\n", threading.Lock()

    def once(self):
        started = time.time()
        try:
            lines, up, problem = self.collector.read(), 1, None
        except Exception as error:       # the API is down, the token was revoked, an answer was not JSON
            # the counts of the last good reading stay, so that the runs made meanwhile are still
            # counted when the API is back; what is running right now is not known and is left out
            lines, up, problem = list(self.collector.runs), 0, error
        lines += ["# HELP automation_up 1 when the last reading of the API worked.", "# TYPE automation_up gauge", "automation_up %d" % up,
                  "# HELP automation_reading_duration_seconds How long the last reading took.", "# TYPE automation_reading_duration_seconds gauge",
                  "automation_reading_duration_seconds %.3f" % (time.time() - started)]
        if up:
            lines += ["# HELP automation_last_reading_timestamp_seconds When the API was last read.",
                      "# TYPE automation_last_reading_timestamp_seconds gauge",
                      "automation_last_reading_timestamp_seconds %.3f" % time.time()]
        with self.lock:
            self.text = "\n".join(lines) + "\n"
        return problem

    def pause(self, problem):
        """Seconds until the next reading: sooner after one that failed. In Kubernetes the first
        reading of a new pod is often refused, until the network policies have learned of the pod."""
        return min(self.interval, 15) if problem else self.interval

    def forever(self):
        was = "not read yet"
        while True:
            problem = self.once()
            said = type(problem).__name__ + ": " + str(problem)[:200] if problem else None
            if said != was:              # the state changed: one line, not one a minute
                print("reading failed: " + said if said else "reading the API works", flush=True)
                was = said
            time.sleep(self.pause(problem))

    def handler(self):
        exporter = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.split("?")[0] == "/metrics":
                    with exporter.lock:
                        body = exporter.text.encode("utf-8")
                    kind = "text/plain; version=0.0.4; charset=utf-8"
                elif self.path == "/healthz":
                    body, kind = b"ok\n", "text/plain"
                else:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *arguments):
                pass

        return Handler


def main():
    base = os.environ.get("AUTOMATION_URL", "")
    if not base:
        sys.exit(__doc__)
    token = os.environ.get("AUTOMATION_TOKEN", "")
    if os.environ.get("AUTOMATION_TOKEN_FILE"):
        with open(os.environ["AUTOMATION_TOKEN_FILE"], encoding="utf-8") as source:
            token = source.read().strip()
    api = Api(base, token, insecure=os.environ.get("AUTOMATION_INSECURE") == "1")
    exporter = Exporter(Collector(api, int(os.environ.get("AUTOMATION_RECOUNT", "60"))), int(os.environ.get("AUTOMATION_INTERVAL", "60")))
    host, _, port = os.environ.get("AUTOMATION_LISTEN", ":9741").rpartition(":")
    server = http.server.ThreadingHTTPServer((host, int(port)), exporter.handler())
    # as the first process of a container it would ignore SIGTERM and be killed after the grace period
    signal.signal(signal.SIGTERM, lambda *arguments: sys.exit(0))
    threading.Thread(target=exporter.forever, daemon=True).start()
    print("serving /metrics on %s:%s, reading %s every %d s" % (host or "*", port, base, exporter.interval), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
