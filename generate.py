#!/usr/bin/env python3
"""Generates the Grafana dashboards for midPoint from the definitions below.

    python3 generate.py            writes dashboards/*.json and the copies inside the Helm chart
    python3 generate.py --check    fails if the files on disk differ from what would be written

The dashboards read the metrics of midpoint-exporter (https://github.com/lukas-pastva/midpoint-exporter).
Edit this file, not the JSON: the JSON is regenerated.
"""
import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "dashboards"
CHART = ROOT / "charts" / "midpoint-grafana-dashboards"

DS = {"type": "prometheus", "uid": "${datasource}"}
SEL = 'job="$job",instance="$instance"'

# Rates are taken over a fixed window: the exporter reads midPoint once a minute by default, so
# Grafana's $__rate_interval (made for 15-30 s scrapes) would often hold a single sample.
WINDOW = "5m"

# Status colours mean good or bad and nothing else. Series get Grafana's own palette.
GOOD, WARNING, SERIOUS, CRITICAL, NEUTRAL = "#0aac23", "#fbb315", "#f18a59", "#dc3c3d", "#8e8e8e"


def m(metric, labels=""):
    """A metric of the selected midPoint, with further label matchers."""
    return "%s{%s%s}" % (metric, SEL, "," + labels if labels else "")


def rate(metric, labels=""):
    return "rate(%s[%s])" % (m(metric, labels), WINDOW)


# ------------------------------------------------------------------------------------------------
# panels
# ------------------------------------------------------------------------------------------------

def target(expr, legend="", ref="A", instant=False, table=False):
    made = {"refId": ref, "expr": expr, "datasource": DS, "editorMode": "code", "range": not instant, "instant": instant}
    if legend:
        made["legendFormat"] = legend
    if table:
        made["format"] = "table"
    return made


def targets(queries, instant=False, table=False):
    """queries: an expression, or a list of (expression, legend)."""
    if isinstance(queries, str):
        queries = [(queries, "")]
    return [target(expr, legend, chr(ord("A") + index), instant, table) for index, (expr, legend) in enumerate(queries)]


def steps(*pairs, base=GOOD):
    """Thresholds: steps(0.7, WARNING, 0.85, CRITICAL) is good below 0.7."""
    made = [{"color": base, "value": None}]
    for index in range(0, len(pairs), 2):
        made.append({"color": pairs[index + 1], "value": pairs[index]})
    return {"mode": "absolute", "steps": made}


def mapping(values):
    """values: {number: (text, colour)}"""
    return [{"type": "value", "options": {str(number): {"text": text, "color": colour, "index": index}
                                          for index, (number, (text, colour)) in enumerate(values.items())}}]


def panel(kind, title, description, queries, instant=False, **extra):
    made = {"type": kind, "title": title, "datasource": DS, "targets": targets(queries, instant=instant)}
    if description:
        made["description"] = description
    made.update(extra)
    return made


def stat(title, queries, unit="short", description="", thresholds=None, mappings=None, decimals=None,
         colour="value", text="auto", spark=False, no_value="–", fields=""):
    """One current value. Coloured only when the colour means good or bad."""
    defaults = {"unit": unit, "noValue": no_value,
                "thresholds": thresholds or steps(base="text"),
                "color": {"mode": "thresholds"}}
    if mappings:
        defaults["mappings"] = mappings
    if decimals is not None:
        defaults["decimals"] = decimals
    return panel("stat", title, description, queries, instant=not spark,
                 fieldConfig={"defaults": defaults, "overrides": []},
                 options={"reduceOptions": {"calcs": ["lastNotNull"], "fields": fields, "values": False},
                          "colorMode": colour, "graphMode": "area" if spark else "none", "textMode": text,
                          "justifyMode": "auto", "orientation": "auto", "wideLayout": True})


def timeseries(title, queries, unit="short", description="", stack=False, minimum=0, maximum=None, decimals=None,
               legend="list", fill=8, overrides=None, thresholds=None):
    """A trend. One unit per panel: two measures of different scale get two panels."""
    custom = {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 30 if stack else fill, "showPoints": "never",
              "spanNulls": False, "lineInterpolation": "linear", "axisPlacement": "auto",
              "stacking": {"mode": "normal" if stack else "none", "group": "A"}}
    defaults = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"}}
    if minimum is not None:
        defaults["min"] = minimum
    if maximum is not None:
        defaults["max"] = maximum
    if decimals is not None:
        defaults["decimals"] = decimals
    if thresholds:
        defaults["thresholds"] = thresholds
        custom["thresholdsStyle"] = {"mode": "dashed"}
    calcs = ["lastNotNull", "max"] if legend == "table" else []
    return panel("timeseries", title, description, queries,
                 fieldConfig={"defaults": defaults, "overrides": overrides or []},
                 options={"legend": {"displayMode": legend, "placement": "bottom", "showLegend": True, "calcs": calcs},
                          "tooltip": {"mode": "multi", "sort": "desc"}})


def meters(title, queries, description="", thresholds=None, unit="percentunit", maximum=1):
    """Several ratios, each against its own limit: one bar per row."""
    return panel("bargauge", title, description, queries, instant=True,
                 fieldConfig={"defaults": {"unit": unit, "min": 0, "max": maximum, "decimals": 0,
                                           "thresholds": thresholds or steps(0.7, WARNING, 0.85, CRITICAL),
                                           "color": {"mode": "thresholds"}}, "overrides": []},
                 options={"displayMode": "basic", "orientation": "horizontal", "showUnfilled": True,
                          "valueMode": "color", "namePlacement": "left", "minVizHeight": 16, "minVizWidth": 8,
                          "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}})


def timeline(title, queries, states, description=""):
    """A state over time, one row per series. states: {number: (text, colour)}"""
    return panel("state-timeline", title, description, queries,
                 fieldConfig={"defaults": {"custom": {"fillOpacity": 85, "lineWidth": 0}, "mappings": mapping(states),
                                           "color": {"mode": "thresholds"}, "thresholds": steps(base=NEUTRAL)},
                              "overrides": []},
                 options={"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.8,
                          "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"},
                          "tooltip": {"mode": "single"}})


def table(title, columns, key, description="", sort=None):
    """One row per value of the label `key`, one column per query.

    columns: list of (header, expression, properties); properties is a dict with any of unit,
    decimals, mappings, thresholds (colours the text of the cell), width.
    """
    queries, overrides, rename, order = [], [], {}, {key: 0}
    for index, (header, expr, properties) in enumerate(columns):
        ref = chr(ord("A") + index)
        queries.append(target(expr, ref=ref, instant=True, table=True))
        rename["Value #" + ref] = header
        order["Value #" + ref] = index + 1
        wanted = []
        for name, value in properties.items():
            if name == "thresholds":
                wanted.append({"id": "thresholds", "value": value})
                wanted.append({"id": "custom.cellOptions", "value": {"type": "color-text"}})
            elif name == "mappings":
                wanted.append({"id": "mappings", "value": value})
                wanted.append({"id": "custom.cellOptions", "value": {"type": "color-text"}})
            elif name == "width":
                wanted.append({"id": "custom.width", "value": value})
            else:
                wanted.append({"id": name, "value": value})
        if wanted:
            overrides.append({"matcher": {"id": "byName", "options": header}, "properties": wanted})
    made = {"type": "table", "title": title, "datasource": DS, "targets": queries,
            "transformations": [
                {"id": "merge", "options": {}},
                {"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": rename, "indexByName": order}}],
            "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": True},
                                         "noValue": "–", "color": {"mode": "thresholds"},
                                         "thresholds": steps(base="text")},
                            "overrides": overrides},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}}
    if sort:
        made["options"]["sortBy"] = [{"displayName": sort[0], "desc": sort[1]}]
    if description:
        made["description"] = description
    return made


def text(content):
    return {"type": "text", "title": "", "options": {"mode": "markdown", "content": content}, "transparent": True}


class Board:
    """Places panels on Grafana's 24-column grid, left to right, row by row."""

    def __init__(self, uid, title, description):
        self.uid, self.title, self.description = uid, title, description
        self.panels, self.x, self.y, self.row_height = [], 0, 0, 0

    def row(self, title):
        self._wrap()
        self.panels.append({"type": "row", "title": title, "collapsed": False, "panels": [],
                            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}})
        self.y += 1

    def add(self, made, w, h):
        if self.x + w > 24:
            self._wrap()
        made["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
        self.x += w
        self.row_height = max(self.row_height, h)
        self.panels.append(made)

    def _wrap(self):
        self.y += self.row_height
        self.x, self.row_height = 0, 0

    def json(self):
        for index, made in enumerate(self.panels):
            made["id"] = index + 1
        variable = lambda name, label, query: {
            "name": name, "label": label, "type": "query", "datasource": DS, "definition": query,
            "query": {"query": query, "refId": "variable-" + name, "qryType": 1},
            "refresh": 2, "sort": 1, "multi": False, "includeAll": False, "hide": 0, "options": [], "current": {}}
        return {
            "uid": self.uid, "title": self.title, "description": self.description, "tags": ["midpoint"],
            "timezone": "browser", "editable": True, "graphTooltip": 1, "refresh": "1m",
            "time": {"from": "now-6h", "to": "now"}, "schemaVersion": 39, "version": 1,
            "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
                                      "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts",
                                      "type": "dashboard"}]},
            "links": [{"type": "dashboards", "title": "midPoint", "tags": ["midpoint"], "asDropdown": False,
                       "includeVars": True, "keepTime": True, "targetBlank": False, "icon": "external link"}],
            "templating": {"list": [
                {"name": "datasource", "label": "Data source", "type": "datasource", "query": "prometheus",
                 "refresh": 1, "hide": 0, "multi": False, "includeAll": False, "options": [], "current": {}},
                variable("job", "Job", "label_values(midpoint_up, job)"),
                variable("instance", "midPoint", 'label_values(midpoint_up{job="$job"}, instance)'),
            ]},
            "panels": self.panels,
        }


# ------------------------------------------------------------------------------------------------
# expressions used on more than one dashboard
# ------------------------------------------------------------------------------------------------

REQUESTS = rate("midpoint_tomcat_global_request_seconds_count")
LATENCY = "%s / (%s > 0)" % (rate("midpoint_tomcat_global_request_seconds_sum"), REQUESTS)
ERRORS = rate("midpoint_tomcat_global_error_total")
ERROR_RATIO = "%s / (%s > 0)" % (ERRORS, REQUESTS)

THREADS = "%s / (%s > 0)" % (m("midpoint_tomcat_threads_busy_threads"), m("midpoint_tomcat_threads_config_max_threads"))
CONNECTIONS = "%s / (%s > 0)" % (m("midpoint_tomcat_connections_current_connections"),
                                 m("midpoint_tomcat_connections_config_max_connections"))
HEAP = "%s / (%s > 0)" % (m("midpoint_jvm_memory_used_bytes", 'area="heap"'), m("midpoint_jvm_memory_max_bytes", 'area="heap"'))
FILES = "%s / (%s > 0)" % (m("midpoint_process_files_open_files"), m("midpoint_process_files_max_files"))
DISK = "1 - %s / (%s > 0)" % (m("midpoint_disk_free_bytes"), m("midpoint_disk_total_bytes"))
CPU = m("midpoint_process_cpu_usage")
LOAD = "%s / (%s > 0)" % (m("midpoint_system_load_average_1m"), m("midpoint_system_cpu_count"))
GC_OVERHEAD = m("midpoint_jvm_gc_overhead")

SATURATION = [(THREADS, "Tomcat threads busy"), (CONNECTIONS, "Tomcat connections"), (HEAP, "JVM heap"),
              (CPU, "CPU of the JVM"), (FILES, "Open files"), (DISK, "Disk")]

# The fullest of the pools above. `or` keeps one series per label set, so each ratio gets its own label first.
WORST = "max(%s)" % " or ".join('label_replace(%s, "pool", "%s", "", "")' % (expr, name) for expr, name in SATURATION)

RESOURCES_DOWN = "count(%s == 0 unless on (job, instance, resource) %s == 1) or vector(0)" % (
    m("midpoint_resource_up"), m("midpoint_resource_maintenance"))
TASKS_FAILED = "count(%s == 1) or vector(0)" % m("midpoint_task_last_run_result", 'result=~"fatal_error|partial_error"')
ITEMS_FAILED = "sum(%s) or vector(0)" % m("midpoint_task_items", 'outcome="failure"')
NODES_BAD = "(count(%s == 0 or %s == 1) or vector(0))" % (m("midpoint_node_up"), m("midpoint_node_error"))
COLLECTORS_FAILING = "count(%s == 0) or vector(0)" % m("midpoint_exporter_collector_success")

UP_STATES = {1: ("UP", GOOD), 0: ("DOWN", CRITICAL)}
COUNT_OF_PROBLEMS = steps(1, CRITICAL, base=GOOD)

# The result of the last run of a task as a number, worst last.
TASK_RESULT = " or ".join("(max by (task) (%s) * %d)" % (m("midpoint_task_last_run_result", 'result=~"%s"' % results), code)
                          for results, code in [("success|not_applicable", 1), ("warning|handled_error", 2),
                                                ("in_progress", 3), ("partial_error", 4), ("fatal_error", 5),
                                                ("unknown", 6)])
TASK_RESULTS = {1: ("success", GOOD), 2: ("warning", WARNING), 3: ("in progress", NEUTRAL),
                4: ("partial error", SERIOUS), 5: ("fatal error", CRITICAL), 6: ("unknown", NEUTRAL)}

TASK_STATE = " or ".join("(max by (task) (%s) * %d)" % (m("midpoint_task_execution_state", 'state="%s"' % state), code)
                         for state, code in [("running", 1), ("runnable", 2), ("waiting", 3), ("suspended", 4), ("closed", 5)])
TASK_STATES = {1: ("running", "text"), 2: ("runnable", "text"), 3: ("waiting", "text"),
               4: ("suspended", WARNING), 5: ("closed", NEUTRAL)}


# ------------------------------------------------------------------------------------------------
# dashboards
# ------------------------------------------------------------------------------------------------

def golden_signals():
    board = Board("midpoint-golden-signals", "midPoint / Golden signals",
                  "Latency, traffic, errors and saturation of one midPoint: is it serving its users, and how close is it to its limits?")
    board.add(stat("midPoint", m("midpoint_up"), mappings=mapping(UP_STATES), colour="background",
                   description="Health endpoint of midPoint as the exporter sees it. No value: the exporter itself is not delivering."), 3, 4)
    board.add(stat("Requests", REQUESTS, unit="reqps", decimals=2, spark=True,
                   description="Traffic: HTTP requests served by Tomcat, GUI and REST together. The exporter's own requests are in it (about one per second)."), 4, 4)
    board.add(stat("Average response time", LATENCY, unit="s", decimals=0, spark=True, thresholds=steps(1, WARNING, 3, CRITICAL, base="text"),
                   description="Latency: time spent on requests divided by their number. Tomcat keeps no histogram, so there are no percentiles."), 4, 4)
    board.add(stat("Failed requests", "(%s) or vector(0)" % ERROR_RATIO, unit="percentunit", decimals=1, spark=True,
                   thresholds=steps(0.01, WARNING, 0.05, CRITICAL),
                   description="Errors: share of requests Tomcat counted as failed. That is answers with status 400 and above, so wrong passwords and missing pages are in it too."), 4, 4)
    board.add(stat("Fullest pool", WORST, unit="percentunit", decimals=0, thresholds=steps(0.7, WARNING, 0.85, CRITICAL),
                   description="Saturation: the highest of the ratios in the Saturation row (threads, connections, heap, CPU, open files, disk)."), 3, 4)
    board.add(_legend(stat("Version", m("midpoint_build_info"), text="name", description="Version of midPoint."), "{{version}}"), 3, 4)
    board.add(stat("Up for", m("midpoint_process_uptime_seconds"), unit="dtdurations", decimals=0,
                   description="Time since the JVM of midPoint started."), 3, 4)

    board.row("Latency")
    board.add(timeseries("Average response time", [(LATENCY, "all requests")], unit="s",
                         description="Average over %s. A rise with steady traffic points at the repository, a resource or garbage collection." % WINDOW), 10, 8)
    board.add(timeseries("Response time seen from outside", [(m("midpoint_probe_duration_seconds"), "{{probe}}")], unit="s",
                         description="How long the exporter waited for the health endpoint and for a small REST call (who am I). Measured once per round, from where the exporter runs."), 10, 8)
    board.add(stat("Slowest request since start", m("midpoint_tomcat_global_request_max_seconds"), unit="s", decimals=1,
                   description="The longest request Tomcat has served since midPoint started. It never goes down until a restart."), 4, 4)
    board.add(stat("GC pause, longest recent", m("midpoint_jvm_gc_pause_seconds_max"), unit="s", decimals=3,
                   thresholds=steps(1, WARNING, 5, CRITICAL, base="text"),
                   description="Longest recent stop-the-world pause of the garbage collector. Every request waits through it."), 4, 4)

    board.row("Traffic")
    board.add(timeseries("Requests per second", [(REQUESTS, "requests")], unit="reqps"), 8, 7)
    board.add(timeseries("Network traffic of Tomcat", [(rate("midpoint_tomcat_global_received_bytes_total"), "received"),
                                                       (rate("midpoint_tomcat_global_sent_bytes_total"), "sent")], unit="Bps",
                         description="Bytes of request and response bodies per second."), 8, 7)
    board.add(timeseries("User sessions", [(m("midpoint_tomcat_sessions_active_current_sessions"), "active"),
                                           ("%s * 60" % rate("midpoint_tomcat_sessions_created_sessions_total"), "new per minute")],
                         description="GUI sessions. REST requests authenticate each time and open no session."), 8, 7)

    board.row("Errors")
    board.add(timeseries("Failed requests", [("(%s) or (%s * 0)" % (ERROR_RATIO, REQUESTS), "share of requests")], unit="percentunit",
                         thresholds=steps(0.01, WARNING, 0.05, CRITICAL, base="transparent"),
                         description="Share of requests answered with status 400 and above."), 8, 7)
    board.add(timeseries("Failed requests per second", [(ERRORS, "failed")], unit="reqps"), 6, 7)
    for title, expr, description in [
            ("Resources down", RESOURCES_DOWN, "Resources whose last availability status is not up, those in maintenance aside."),
            ("Tasks with errors", TASKS_FAILED, "Open tasks whose last run ended with a fatal or partial error."),
            ("Failed items in tasks", ITEMS_FAILED, "Objects the current runs of the tasks failed to process."),
            ("Nodes with problems", NODES_BAD, "Nodes of midPoint that are down or report an error state."),
            ("Collectors failing", COLLECTORS_FAILING, "Parts of the exporter that could not read midPoint. Their panels are empty or stale.")]:
        board.add(stat(title, expr, description=description, thresholds=COUNT_OF_PROBLEMS, colour="value"), 2, 7)

    board.row("Saturation")
    board.add(meters("How full", SATURATION, description="Each against its own limit: Tomcat's thread pool and connection limit, the maximum heap, the limit of open files, the disk midPoint lives on."), 8, 8)
    board.add(timeseries("Pools over time", SATURATION, unit="percentunit", maximum=1, fill=0,
                         thresholds=steps(0.85, CRITICAL, base="transparent")), 10, 8)
    board.add(timeseries("System load per CPU", [(LOAD, "load / CPUs"), (m("midpoint_system_cpu_usage"), "CPU of the machine"),
                                                 (GC_OVERHEAD, "CPU spent in GC")], unit="percentunit", fill=0,
                         description="Load average of the last minute divided by the number of CPUs: above 100 % work is queueing."), 6, 8)
    return board


def _legend(made, legend):
    made["targets"][0]["legendFormat"] = legend
    return made


def identity_governance():
    board = Board("midpoint-identity-governance", "midPoint / Identity governance",
                  "What midPoint manages: identities, resources and their accounts, approvals and certification.")
    for title, expr in [("Users enabled", m("midpoint_users", 'status="enabled"')),
                        ("Users disabled", m("midpoint_users", 'status="disabled"')),
                        ("Users archived", m("midpoint_users", 'status="archived"')),
                        ("Roles", m("midpoint_objects", 'type="roles"')),
                        ("Orgs", m("midpoint_objects", 'type="orgs"')),
                        ("Services", m("midpoint_objects", 'type="services"')),
                        ("Resources", m("midpoint_objects", 'type="resources"'))]:
        board.add(stat(title, expr, spark=True), 3, 4)
    board.add(stat("Resources down", RESOURCES_DOWN, thresholds=COUNT_OF_PROBLEMS,
                   description="Resources whose last availability status is not up, those in maintenance aside."), 3, 4)

    board.row("Resources")
    accounts = lambda labels: "sum by (resource) (%s)" % m("midpoint_shadows_by_situation", 'kind="account",%s' % labels)
    board.add(table("Resources", [
        ("Status", "max by (resource) (%s)" % m("midpoint_resource_up"), {"mappings": mapping({1: ("up", GOOD), 0: ("down", CRITICAL)}), "width": 90}),
        ("Maintenance", "max by (resource) (%s)" % m("midpoint_resource_maintenance"), {"mappings": mapping({1: ("yes", WARNING), 0: ("–", "text")}), "width": 110}),
        ("Status since", "max by (resource) (%s) * 1000" % m("midpoint_resource_availability_change_timestamp_seconds"), {"unit": "dateTimeFromNow"}),
        ("Accounts", "sum by (resource) (%s)" % m("midpoint_shadows", 'kind="account"'), {}),
        ("Linked", accounts('situation="linked"'), {}),
        ("Without owner", accounts('situation=~"unlinked|unmatched|disputed"'), {"thresholds": steps(1, WARNING, base="text")}),
        ("Dead", "sum by (resource) (%s)" % m("midpoint_shadows_dead", 'kind="account"'), {"thresholds": steps(1, WARNING, base="text")}),
        ("Entitlements", "sum by (resource) (%s)" % m("midpoint_shadows", 'kind="entitlement"'), {}),
    ], key="resource", description="Status is what midPoint saw when it last used or tested the resource. Without owner: accounts midPoint found on the resource and could not link to a user (unlinked, unmatched, disputed)."), 16, 8)
    board.add(timeline("Availability of resources", [("max by (resource) (%s)" % m("midpoint_resource_up"), "{{resource}}")], UP_STATES,
                       description="Last known availability status over time."), 8, 8)

    board.row("Accounts and entitlements")
    board.add(timeseries("Shadows by synchronization situation", [("sum by (situation) (%s)" % m("midpoint_shadows_by_situation"), "{{situation}}")],
                         stack=True, description="linked is the healthy state. unlinked, unmatched and disputed wait for a decision about their owner; deleted waits for cleanup."), 8, 8)
    board.add(timeseries("Shadows by resource and object type", [("sum by (resource, kind, intent) (%s)" % m("midpoint_shadows"), "{{resource}}: {{kind}}/{{intent}}")],
                         legend="table", fill=0, description="A sudden drop is a mass deletion, a sudden rise an import or a new source of accounts."), 10, 8)
    board.add(timeseries("Accounts without owner", [("sum by (resource) (%s)" % m("midpoint_shadows_by_situation", 'kind="account",situation=~"unlinked|unmatched|disputed"'), "{{resource}}")],
                         fill=0, description="Orphaned accounts per resource: a governance finding when the number stays above zero."), 6, 8)

    board.row("Identities")
    board.add(timeseries("Users by status", [(m("midpoint_users"), "{{status}}")], stack=True), 8, 7)
    board.add(timeseries("Objects by type", [(m("midpoint_objects", 'type!~"users|cases|accessCertificationCampaigns"'), "{{type}}")], fill=0, legend="table"), 8, 7)
    board.add(timeseries("Users joining and leaving per day", [("delta(%s[1d])" % m("midpoint_objects", 'type="users"'), "change in a day")],
                         minimum=None, description="Change of the number of users over the last 24 hours."), 8, 7)

    board.row("Approvals and certification")
    board.add(stat("Open cases", m("midpoint_cases_open"), description="Approvals, manual provisioning and correlation cases that are not closed."), 4, 4)
    board.add(stat("Open work items", m("midpoint_work_items_open"), description="Decisions somebody still has to make."), 4, 4)
    board.add(stat("Oldest work item waits", "time() - %s" % m("midpoint_work_item_oldest_open_timestamp_seconds"), unit="dtdurations", decimals=0,
                   no_value="nothing waits", thresholds=steps(3 * 86400, WARNING, 7 * 86400, SERIOUS, base="text"),
                   description="How long the oldest open work item has been waiting for a decision."), 4, 4)
    board.add(timeseries("Open cases and work items", [(m("midpoint_cases_open"), "cases"), (m("midpoint_work_items_open"), "work items")], fill=0), 6, 8)
    board.add(timeseries("Certification campaigns by state", [(m("midpoint_certification_campaigns"), "{{state}}")], stack=True), 6, 8)
    return board


def tasks():
    board = Board("midpoint-tasks", "midPoint / Tasks",
                  "Tasks of midPoint: reconciliation, import, live synchronization, recomputation and the system tasks.")
    for state in ["running", "runnable", "waiting", "suspended", "closed"]:
        board.add(stat(state.capitalize(), m("midpoint_tasks", 'execution_state="%s"' % state), spark=True,
                       description="Tasks in execution state %s, subtasks included." % state), 3, 4)
    board.add(stat("With errors", TASKS_FAILED, thresholds=COUNT_OF_PROBLEMS, description="Open tasks whose last run ended with a fatal or partial error."), 3, 4)
    board.add(stat("Failed items", ITEMS_FAILED, thresholds=COUNT_OF_PROBLEMS, description="Objects the current runs failed to process."), 3, 4)
    board.add(stat("Scheduler", "min(%s)" % m("midpoint_node_scheduler_running"), mappings=mapping({1: ("running", GOOD), 0: ("stopped", CRITICAL)}),
                   description="Whether the task scheduler runs on every node. A stopped scheduler runs no tasks."), 3, 4)

    board.row("Open tasks")
    late = ("(time() - max by (task) (%s)) - max by (task) (%s > 0)" %
            (m("midpoint_task_last_run_finish_timestamp_seconds"), m("midpoint_task_schedule_interval_seconds")))
    board.add(table("Tasks", [
        ("State", TASK_STATE, {"mappings": mapping(TASK_STATES), "width": 110}),
        ("Last result", TASK_RESULT, {"mappings": mapping(TASK_RESULTS), "width": 120}),
        ("Last run finished", "max by (task) (%s) * 1000" % m("midpoint_task_last_run_finish_timestamp_seconds"), {"unit": "dateTimeFromNow"}),
        ("Took", "max by (task) (%s)" % m("midpoint_task_last_run_duration_seconds"), {"unit": "s", "decimals": 1}),
        ("Every", "max by (task) (%s > 0)" % m("midpoint_task_schedule_interval_seconds"), {"unit": "dtdurations"}),
        ("Late by", "(%s) > 0" % late, {"unit": "dtdurations", "thresholds": steps(1, WARNING, base="text")}),
        ("Progress", "max by (task) (%s)" % m("midpoint_task_progress"), {}),
        ("Items ok", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="success"'), {}),
        ("Items failed", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="failure"'), {"thresholds": steps(1, CRITICAL, base="text")}),
        ("Items skipped", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="skip"'), {}),
    ], key="task", description="Open root tasks. Late by: for a task with an interval, how much longer than one interval ago its last run finished. Item counts are those of the current or last run."), 24, 10)

    board.row("History")
    board.add(timeline("Result of the last run", [(TASK_RESULT, "{{task}}")], TASK_RESULTS,
                       description="For every task, how its last run ended, over time."), 12, 9)
    board.add(timeline("Execution state", [(TASK_STATE, "{{task}}")], TASK_STATES), 12, 9)
    board.add(timeseries("Duration of the last run", [("max by (task) (%s)" % m("midpoint_task_last_run_duration_seconds"), "{{task}}")],
                         unit="s", legend="table", fill=0, description="A run that takes longer every day will one day not fit into its interval."), 12, 8)
    board.add(timeseries("Failed items", [("max by (task) (%s) > 0" % m("midpoint_task_items", 'outcome="failure"'), "{{task}}")], legend="table", fill=0,
                         description="Only tasks that have failed items are drawn."), 6, 8)
    board.add(timeseries("Tasks by execution state", [(m("midpoint_tasks", 'execution_state!="closed"'), "{{execution_state}}")], stack=True), 6, 8)
    return board


def jvm():
    board = Board("midpoint-jvm", "midPoint / JVM and Tomcat",
                  "The Java process midPoint runs in: memory, garbage collection, threads, CPU, files, and Tomcat's pools.")
    board.add(stat("Heap used", HEAP, unit="percentunit", decimals=0, thresholds=steps(0.8, WARNING, 0.9, CRITICAL), spark=True), 4, 4)
    board.add(stat("Heap after GC", m("midpoint_jvm_memory_usage_after_gc"), unit="percentunit", decimals=0, thresholds=steps(0.7, WARNING, 0.85, CRITICAL), spark=True,
                   description="Share of the long-lived heap still used after the last collection. This, not the sawtooth of used heap, tells whether memory is running out."), 4, 4)
    board.add(stat("CPU spent in GC", GC_OVERHEAD, unit="percentunit", decimals=1, thresholds=steps(0.1, WARNING, 0.25, CRITICAL), spark=True), 4, 4)
    board.add(stat("CPU of the JVM", CPU, unit="percentunit", decimals=0, thresholds=steps(0.7, WARNING, 0.9, CRITICAL), spark=True), 4, 4)
    board.add(stat("Threads", m("midpoint_jvm_threads_live_threads"), spark=True), 4, 4)
    board.add(stat("Up for", m("midpoint_process_uptime_seconds"), unit="dtdurations", decimals=0), 4, 4)

    board.row("Memory")
    board.add(timeseries("Heap", [(m("midpoint_jvm_memory_used_bytes", 'area="heap"'), "used"),
                                  (m("midpoint_jvm_memory_committed_bytes", 'area="heap"'), "committed"),
                                  (m("midpoint_jvm_memory_max_bytes", 'area="heap"'), "max")], unit="bytes", fill=0), 8, 8)
    board.add(timeseries("Outside the heap", [(m("midpoint_jvm_memory_used_bytes", 'area="nonheap"'), "used"),
                                              (m("midpoint_jvm_memory_committed_bytes", 'area="nonheap"'), "committed")], unit="bytes", fill=0,
                         description="Metaspace, code cache and the like."), 8, 8)
    board.add(timeseries("Long-lived heap after GC", [(m("midpoint_jvm_gc_live_data_size_bytes"), "live data"),
                                                      (m("midpoint_jvm_gc_max_data_size_bytes"), "max")], unit="bytes", fill=0,
                         description="Size of the old generation after a collection. A line that only climbs is a leak."), 8, 8)

    board.row("Garbage collection")
    pauses = rate("midpoint_jvm_gc_pause_seconds_count")
    board.add(timeseries("Time in GC pauses", [(rate("midpoint_jvm_gc_pause_seconds_sum"), "paused")], unit="percentunit",
                         description="Share of time the JVM stood still for the garbage collector."), 6, 7)
    board.add(timeseries("GC pauses per minute", [("%s * 60" % pauses, "pauses")]), 6, 7)
    board.add(timeseries("Average GC pause", [("%s / (%s > 0)" % (rate("midpoint_jvm_gc_pause_seconds_sum"), pauses), "average"),
                                              (m("midpoint_jvm_gc_pause_seconds_max"), "longest recent")], unit="s", fill=0), 6, 7)
    board.add(timeseries("Allocation", [(rate("midpoint_jvm_gc_memory_allocated_bytes_total"), "allocated"),
                                        (rate("midpoint_jvm_gc_memory_promoted_bytes_total"), "promoted to old generation")], unit="Bps", fill=0), 6, 7)

    board.row("CPU, threads and files")
    board.add(timeseries("CPU", [(CPU, "JVM of midPoint"), (m("midpoint_system_cpu_usage"), "whole machine")], unit="percentunit", fill=0), 6, 7)
    board.add(timeseries("System load", [(m("midpoint_system_load_average_1m"), "load, 1 minute"), (m("midpoint_system_cpu_count"), "CPUs")], fill=0), 6, 7)
    board.add(timeseries("JVM threads", [(m("midpoint_jvm_threads_live_threads"), "live"), (m("midpoint_jvm_threads_daemon_threads"), "daemon"),
                                         (m("midpoint_jvm_threads_peak_threads"), "peak")], fill=0), 6, 7)
    board.add(timeseries("Open files", [(m("midpoint_process_files_open_files"), "open"), (m("midpoint_process_files_max_files"), "limit")], fill=0), 6, 7)

    board.row("Tomcat")
    board.add(timeseries("Request threads", [(m("midpoint_tomcat_threads_busy_threads"), "busy"), (m("midpoint_tomcat_threads_current_threads"), "in the pool"),
                                             (m("midpoint_tomcat_threads_config_max_threads"), "max")], fill=0,
                         description="When busy reaches max, new requests wait."), 8, 7)
    board.add(timeseries("Connections", [(m("midpoint_tomcat_connections_current_connections"), "open"),
                                         (m("midpoint_tomcat_connections_keepalive_current_connections"), "keep-alive")], fill=0), 8, 7)
    board.add(timeseries("Sessions", [(m("midpoint_tomcat_sessions_active_current_sessions"), "active"),
                                      ("%s * 3600" % rate("midpoint_tomcat_sessions_expired_sessions_total"), "expired per hour"),
                                      ("%s * 3600" % rate("midpoint_tomcat_sessions_rejected_sessions_total"), "rejected per hour")], fill=0), 8, 7)

    board.row("Disk and classes")
    board.add(timeseries("Disk", [(m("midpoint_disk_free_bytes"), "free"), (m("midpoint_disk_total_bytes"), "total")], unit="bytes", fill=0,
                         description="The file system of midPoint's working directory."), 12, 7)
    board.add(timeseries("Loaded classes", [(m("midpoint_jvm_classes_loaded_classes"), "classes")], fill=0), 12, 7)
    return board


def exporter():
    board = Board("midpoint-exporter", "midPoint / Exporter",
                  "Health of midpoint-exporter itself: can it read midPoint, what does it cost midPoint, does pushing work.")
    board.add(stat("Exporter", "max(%s)" % m("midpoint_exporter_build_info"), mappings=mapping({1: ("delivering", GOOD)}), no_value="no data",
                   colour="background", description="No data: nothing arrives from the exporter, neither scraped nor pushed."), 4, 4)
    board.add(_legend(stat("Version", m("midpoint_exporter_build_info"), text="name"), "{{version}}"), 3, 4)
    board.add(stat("Collectors failing", COLLECTORS_FAILING, thresholds=COUNT_OF_PROBLEMS), 3, 4)
    board.add(stat("Login to midPoint", m("midpoint_exporter_authentication_paused"), mappings=mapping({0: ("accepted", GOOD), 1: ("REFUSED", CRITICAL)}), colour="background",
                   description="REFUSED: midPoint answered 401. The exporter stopped sending its credentials for a while, so that it does not lock its own account. Check the password and whether the user is locked or disabled."), 4, 4)
    board.add(stat("Requests to midPoint", "sum(%s)" % rate("midpoint_exporter_http_requests_total"), unit="reqps", decimals=2, spark=True,
                   description="What the monitoring costs midPoint. Each request is also a login, which midPoint may record in its audit."), 4, 4)
    board.add(stat("Push queue", m("midpoint_exporter_remote_write_queue_length"), thresholds=steps(3, WARNING, 60, CRITICAL), no_value="pull only",
                   description="Rounds of metrics waiting to be pushed. Above zero for long: the receiver is unreachable."), 3, 4)
    board.add(stat("Samples dropped", "sum(increase(%s[1d]))" % m("midpoint_exporter_remote_write_dropped_samples_total"), thresholds=COUNT_OF_PROBLEMS, no_value="pull only", decimals=0,
                   description="Samples lost in the last day: the queue was full or the receiver refused them."), 3, 4)

    board.row("Reading midPoint")
    board.add(timeline("Collectors", [(m("midpoint_exporter_collector_success"), "{{collector}}")], {1: ("ok", GOOD), 0: ("failing", CRITICAL)},
                       description="Each collector reads one part of midPoint. While one fails its metrics are missing, not stale."), 12, 8)
    board.add(timeseries("Duration of a collector run", [(m("midpoint_exporter_collector_duration_seconds"), "{{collector}}")], unit="s", fill=0, legend="table"), 12, 8)
    board.add(timeseries("Requests to midPoint by collector", [("sum by (collector) (%s)" % rate("midpoint_exporter_http_requests_total"), "{{collector}}")],
                         unit="reqps", stack=True), 8, 8)
    board.add(timeseries("Answers of midPoint by status", [("sum by (code) (%s)" % rate("midpoint_exporter_http_requests_total"), "{{code}}")],
                         unit="reqps", fill=0, description="Anything but 200 deserves a look in the log of the exporter. error: no answer at all."), 8, 8)
    board.add(timeseries("Age of the data", [("time() - %s" % m("midpoint_exporter_collector_last_success_timestamp_seconds"), "{{collector}}")],
                         unit="s", fill=0, description="Time since each collector last succeeded. The inventory runs every five minutes by default, the others every minute."), 8, 8)

    board.row("Pushing (remote write)")
    board.add(timeseries("Push requests", [("sum by (result) (%s) * 60" % rate("midpoint_exporter_remote_write_requests_total"), "{{result}} per minute")], fill=0,
                         description="success, retry (receiver unreachable or busy) and rejected (receiver refused the data)."), 8, 7)
    board.add(timeseries("Samples pushed per second", [(rate("midpoint_exporter_remote_write_samples_total"), "samples")], fill=0), 8, 7)
    board.add(timeseries("Queue", [(m("midpoint_exporter_remote_write_queue_length"), "rounds waiting")], fill=0), 8, 7)
    return board


BOARDS = [golden_signals, identity_governance, tasks, jvm, exporter]


def render():
    files = {}
    for build in BOARDS:
        board = build()
        files[board.uid + ".json"] = json.dumps(board.json(), indent=2, ensure_ascii=False) + "\n"
    return files


def main():
    files = render()
    targets_ = [OUT, CHART / "dashboards"]
    if "--check" in sys.argv:
        stale = [str(folder / name) for folder in targets_ for name, content in files.items()
                 if not (folder / name).exists() or (folder / name).read_text(encoding="utf-8") != content]
        stale += [str(path) for folder in targets_ for path in folder.glob("*.json") if path.name not in files]
        rules = (ROOT / "alerts" / "midpoint.rules.yml").read_text(encoding="utf-8")
        if (CHART / "rules" / "midpoint.rules.yml").read_text(encoding="utf-8") != rules:
            stale.append(str(CHART / "rules" / "midpoint.rules.yml"))
        if stale:
            sys.exit("out of date, run generate.py: " + ", ".join(stale))
        print("up to date: %d dashboards" % len(files))
        return
    for folder in targets_:
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*.json"):
            path.unlink()
        for name, content in files.items():
            (folder / name).write_text(content, encoding="utf-8")
    (CHART / "rules").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "alerts" / "midpoint.rules.yml", CHART / "rules" / "midpoint.rules.yml")
    for name, content in files.items():
        print("%-40s %3d panels" % (name, content.count('"gridPos"')))


if __name__ == "__main__":
    main()
