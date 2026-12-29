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

# Labels the midPoints are grouped by, besides `instance`: (label, title of its filter). Every
# dashboard gets a filter for each of them. The chart of midpoint-exporter sets them from its
# `labels`. For a fleet that is grouped differently, change the list and run this script again.
GROUPS = [("env", "Environment"), ("country", "Country")]

# One midPoint: what the dashboards about a single instance select. There is no `job` in it, so
# that it does not matter how a midPoint delivers its metrics or what its scrape job is called.
SEL = 'instance="$instance"'
# Every midPoint the filters let through: what the dashboard of all instances selects.
FLEET = ",".join(['%s=~"$%s"' % (label, label) for label, _ in GROUPS] + ['instance=~"$instance"'])
# A row of a table of midPoints: the instance and the labels it is grouped by.
BY = ", ".join(["instance"] + [label for label, _ in GROUPS])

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


def fleet(expr):
    """The same expression for every midPoint the filters let through instead of the chosen one."""
    return expr.replace(SEL, FLEET)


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
               legend="list", fill=8, overrides=None, thresholds=None, soft_max=None, soft_min=None, by_name=False):
    """A trend. One unit per panel: two measures of different scale get two panels.

    soft_max: the top of the axis while the values stay below it. For what is zero when all is
    well: without it Grafana draws a flat zero on an axis that runs to 100.
    by_name: a series keeps its colour whichever other series are drawn. For panels that compare
    midPoints: an instance has the same colour in every panel and under every filter.
    """
    custom = {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 30 if stack else fill, "showPoints": "never",
              "spanNulls": False, "lineInterpolation": "linear", "axisPlacement": "auto",
              "stacking": {"mode": "normal" if stack else "none", "group": "A"}}
    defaults = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic-by-name" if by_name else "palette-classic"}}
    if minimum is not None:
        defaults["min"] = minimum
    if maximum is not None:
        defaults["max"] = maximum
    if decimals is not None:
        defaults["decimals"] = decimals
    if thresholds:
        defaults["thresholds"] = thresholds
        custom["thresholdsStyle"] = {"mode": "dashed"}
    if soft_max is not None:
        custom["axisSoftMax"] = soft_max
    if soft_min is not None:
        custom["axisSoftMin"] = soft_min
    calcs = ["lastNotNull", "max"] if legend == "table" else []
    return panel("timeseries", title, description, queries,
                 fieldConfig={"defaults": defaults, "overrides": overrides or []},
                 options={"legend": {"displayMode": legend, "placement": "bottom", "showLegend": True, "calcs": calcs},
                          "tooltip": {"mode": "multi", "sort": "desc"}})


def meters(title, queries, description="", thresholds=None, unit="percentunit", maximum=1, name_size=None):
    """Several ratios, each against its own limit: one bar per row.

    name_size: a fixed size of the names and values. Grafana sizes them by the height of the bar
    and cuts what does not fit, which is fine for a word and loses the end of a path.
    """
    made = panel("bargauge", title, description, queries, instant=True,
                 fieldConfig={"defaults": {"unit": unit, "min": 0, "max": maximum, "decimals": 0,
                                           "thresholds": thresholds or steps(0.7, WARNING, 0.85, CRITICAL),
                                           "color": {"mode": "thresholds"}}, "overrides": []},
                 options={"displayMode": "basic", "orientation": "horizontal", "showUnfilled": True,
                          "valueMode": "color", "namePlacement": "left", "minVizHeight": 16, "minVizWidth": 8,
                          "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}})
    if name_size:
        made["options"]["text"] = {"titleSize": name_size, "valueSize": name_size + 4}
    return made


def timeline(title, queries, states, description=""):
    """A state over time, one row per series. states: {number: (text, colour)}

    The colour mode must not be "thresholds": with it Grafana turns numbers into threshold
    ranges before the value mappings see them, and every state gets the base colour.
    """
    return panel("state-timeline", title, description, queries,
                 fieldConfig={"defaults": {"custom": {"fillOpacity": 85, "lineWidth": 0}, "mappings": mapping(states),
                                           "color": {"mode": "fixed", "fixedColor": NEUTRAL}},
                              "overrides": []},
                 options={"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.8,
                          "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"},
                          "tooltip": {"mode": "single"}})


def table(title, columns, key, description="", sort=None, links=None, compact=False):
    """One row per combination of the labels in `key`, one column per query.

    key: a label, or a list of labels and (label, header) pairs.
    columns: list of (header, expression, properties); properties is a dict with any of unit,
    decimals, mappings, thresholds (colours the text of the cell), width, and label: show this
    label of the result (a version, say) instead of its value.
    links: what a click on a cell of the first key column offers, a list of (title, url).
    compact: many columns: headers wrap, columns may get narrow, no filter icon in the headers.
    """
    keys = [(item, item, None) if isinstance(item, str) else (tuple(item) + (None,))[:3]
            for item in ([key] if isinstance(key, str) else key)]
    queries, overrides, hidden = [], [], {"Time": True}
    rename = {label: header for label, header, _ in keys if label != header}
    order = {label: index for index, (label, _, _) in enumerate(keys)}
    for _, header, width in keys:
        if width:
            overrides.append({"matcher": {"id": "byName", "options": header}, "properties": [{"id": "custom.width", "value": width}]})
    for index, (header, expr, properties) in enumerate(columns):
        ref = chr(ord("A") + index)
        queries.append(target(expr, ref=ref, instant=True, table=True))
        field, properties = "Value #" + ref, dict(properties)
        if "label" in properties:
            hidden[field] = True
            field = properties.pop("label")
        rename[field] = header
        order[field] = len(keys) + index
        wanted = []
        for name, value in properties.items():
            if name == "thresholds":
                wanted.append({"id": "thresholds", "value": value})
                wanted.append({"id": "custom.cellOptions", "value": {"type": "color-text"}})
            elif name == "mappings":
                wanted.append({"id": "mappings", "value": value})
                wanted.append({"id": "custom.cellOptions", "value": {"type": "color-text"}})
            elif name == "key_width":
                continue
            elif name == "width":
                wanted.append({"id": "custom.width", "value": value})
            else:
                wanted.append({"id": name, "value": value})
        if wanted:
            overrides.append({"matcher": {"id": "byName", "options": header}, "properties": wanted})
    if links:
        overrides.append({"matcher": {"id": "byName", "options": keys[0][1]},
                          "properties": [{"id": "links", "value": [{"title": name, "url": url} for name, url in links]}]})
    made = {"type": "table", "title": title, "datasource": DS, "targets": queries,
            "transformations": [
                {"id": "merge", "options": {}},
                {"id": "organize", "options": {"excludeByName": hidden, "renameByName": rename, "indexByName": order}}],
            "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}, "filterable": True},
                                         "noValue": "–", "color": {"mode": "thresholds"},
                                         "thresholds": steps(base="text")},
                            "overrides": overrides},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}}}
    if compact:
        made["fieldConfig"]["defaults"]["custom"].update({"filterable": False, "minWidth": 50, "wrapHeaderText": True})
    if sort:
        made["options"]["sortBy"] = [{"displayName": sort[0], "desc": sort[1]}]
    if description:
        made["description"] = description
    return made


def text(content):
    return {"type": "text", "title": "", "options": {"mode": "markdown", "content": content}, "transparent": True}


class Board:
    """Places panels on Grafana's 24-column grid, left to right, row by row.

    fleet: the dashboard is about all midPoints, so `instance` takes several values.
    source: the series whose labels fill the filters. Every midPoint has `midpoint_up`; a dashboard
    about something only some of them deliver names a series of that, so that the list of
    midPoints does not offer those it has nothing to show for.
    """

    def __init__(self, uid, title, description, fleet=False, source="midpoint_up"):
        self.uid, self.title, self.description, self.fleet, self.source = uid, title, description, fleet, source
        self.panels, self.x, self.y, self.row_height, self.last = [], 0, 0, 0, None

    def row(self, title):
        self._wrap()
        self.panels.append({"type": "row", "title": title, "collapsed": False, "panels": [],
                            "gridPos": {"h": 1, "w": 24, "x": 0, "y": self.y}})
        self.y += 1

    def add(self, made, w, h, under=False):
        """under: put the panel below the previous one, in its column, instead of next to it."""
        if under:
            made["gridPos"] = {"h": h, "w": self.last["w"], "x": self.last["x"], "y": self.last["y"] + self.last["h"]}
        else:
            if self.x + w > 24:
                self._wrap()
            made["gridPos"] = {"h": h, "w": w, "x": self.x, "y": self.y}
            self.x += w
        self.last = made["gridPos"]
        self.row_height = max(self.row_height, self.last["y"] + self.last["h"] - self.y)
        self.panels.append(made)

    def _wrap(self):
        self.y += self.row_height
        self.x, self.row_height = 0, 0

    def variables(self):
        def query(name, label, expr, several):
            made = {"name": name, "label": label, "type": "query", "datasource": DS, "definition": expr,
                    "query": {"query": expr, "refId": "variable-" + name, "qryType": 1},
                    "refresh": 2, "sort": 1, "multi": several, "includeAll": several, "hide": 0, "options": [], "current": {}}
            if several:
                # ".*" and not the list of values: a midPoint without the label still passes "All".
                made.update({"allValue": ".*", "current": {"selected": True, "text": ["All"], "value": ["$__all"]}})
            return made
        made = [{"name": "datasource", "label": "Data source", "type": "datasource", "query": "prometheus",
                 "refresh": 1, "hide": 0, "multi": False, "includeAll": False, "options": [], "current": {}}]
        for label, title in GROUPS:
            made.append(query(label, title, "label_values(%s, %s)" % (self.source, label), True))
        groups = ",".join('%s=~"$%s"' % (label, label) for label, _ in GROUPS)
        if "{" in self.source:
            members = self.source.replace("}", "," + groups + "}")
        else:
            members = "%s{%s}" % (self.source, groups)
        made.append(query("instance", "midPoint", "label_values(%s, instance)" % members, self.fleet))
        # Any other label, without a variable of its own: Grafana adds the chosen matchers to every query.
        made.append({"name": "filters", "label": "Filters", "type": "adhoc", "datasource": DS, "filters": [], "hide": 0})
        return made

    def json(self):
        for index, made in enumerate(self.panels):
            made["id"] = index + 1
        return {
            "uid": self.uid, "title": self.title, "description": self.description, "tags": ["midpoint"],
            "timezone": "browser", "editable": True, "graphTooltip": 1, "refresh": "1m",
            "time": {"from": "now-6h", "to": "now"}, "schemaVersion": 39, "version": 1,
            "annotations": {"list": [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
                                      "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts",
                                      "type": "dashboard"}]},
            "links": [{"type": "dashboards", "title": "midPoint", "tags": ["midpoint"], "asDropdown": False,
                       "includeVars": True, "keepTime": True, "targetBlank": False, "icon": "external link"}],
            "templating": {"list": self.variables()},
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
ANY_POOL = " or ".join('label_replace(%s, "pool", "%s", "", "")' % (expr, name) for expr, name in SATURATION)
WORST = "max(%s)" % ANY_POOL

# What is wrong, one series per thing that is wrong ...
RESOURCE_DOWN = "%s == 0 unless on (job, instance, resource) %s == 1" % (m("midpoint_resource_up"), m("midpoint_resource_maintenance"))
TASK_FAILED = "%s == 1" % m("midpoint_task_last_run_result", 'result=~"fatal_error|partial_error"')
NODE_BAD = "%s == 0 or %s == 1" % (m("midpoint_node_up"), m("midpoint_node_error"))
COLLECTOR_FAILING = "%s == 0" % m("midpoint_exporter_collector_success")


# The server under a midPoint that runs on a machine of its own: node_exporter, delivered under this
# job with the `instance` of the midPoint (the playbook in midpoint-ansible does that). File systems
# that are not disks, and the small boot partitions, are left out.
HOST = 'job="midpoint-host"'
HOST_DISKS = HOST + ',fstype!~"tmpfs|ramfs|devtmpfs|overlay|squashfs|vfat|iso9660"'
# Block devices that carry data: no optical drives, no loop devices.
HOST_DEVICES = HOST + ',device!~"sr[0-9]+|loop[0-9]+|ram[0-9]+"'
HOST_USED = "1 - %s / (%s > 0)" % (m("node_filesystem_avail_bytes", HOST_DISKS), m("node_filesystem_size_bytes", HOST_DISKS))
HOST_CPUS = "count(%s)" % m("node_cpu_seconds_total", HOST + ',mode="idle"')
HOST_CPU = "1 - avg(%s)" % rate("node_cpu_seconds_total", HOST + ',mode="idle"')
HOST_MEMORY = "1 - %s / (%s > 0)" % (m("node_memory_MemAvailable_bytes", HOST), m("node_memory_MemTotal_bytes", HOST))
# The levels the disk space runbook acts on: warning at 80 % used, critical at 90 %.
DISK_LEVELS = (0.8, WARNING, 0.9, CRITICAL)


def how_many(series):
    return "count(%s) or vector(0)" % series


# ... and how many of them the chosen midPoint has.
RESOURCES_DOWN = how_many(RESOURCE_DOWN)
TASKS_FAILED = how_many(TASK_FAILED)
ITEMS_FAILED = "sum(%s) or vector(0)" % m("midpoint_task_items", 'outcome="failure"')
NODES_BAD = how_many(NODE_BAD)
COLLECTORS_FAILING = how_many(COLLECTOR_FAILING)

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
# The same states as fills of a timeline. running, runnable and waiting are neither good nor bad,
# so they get hues of their own and not the status colours.
TASK_STATE_FILLS = {1: ("running", "#5794f2"), 2: ("runnable", "#8ab8ff"), 3: ("waiting", "#b877d9"),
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
                   description="Traffic: HTTP requests served by Tomcat, GUI and REST together. The exporter's own requests are in it (about one per second)."), 3, 4)
    board.add(stat("Response time", LATENCY, unit="s", decimals=0, spark=True, thresholds=steps(1, WARNING, 3, CRITICAL, base="text"),
                   description="Latency: average over %s, time spent on requests divided by their number. Tomcat keeps no histogram, so there are no percentiles." % WINDOW), 4, 4)
    board.add(stat("Failed requests", "max(%s) or vector(0)" % ERROR_RATIO, unit="percentunit", decimals=1, spark=True,
                   thresholds=steps(0.01, WARNING, 0.05, CRITICAL),
                   description="Errors: share of requests Tomcat counted as failed. That is answers with status 400 and above, so wrong passwords and missing pages are in it too."), 4, 4)
    board.add(stat("Fullest pool", WORST, unit="percentunit", decimals=0, thresholds=steps(0.7, WARNING, 0.85, CRITICAL),
                   description="Saturation: the highest of the ratios in the Saturation row (threads, connections, heap, CPU, open files, disk)."), 4, 4)
    board.add(_legend(stat("Version", m("midpoint_build_info"), text="name", description="Version of midPoint."), "{{version}}"), 3, 4)
    board.add(stat("Up for", m("midpoint_process_uptime_seconds"), unit="dtdurations", decimals=0,
                   description="Time since the JVM of midPoint started."), 3, 4)

    board.row("Latency")
    board.add(timeseries("Average response time", [(LATENCY, "all requests")], unit="s",
                         description="Average over %s. A rise with steady traffic points at the repository, a resource or garbage collection." % WINDOW), 10, 8)
    board.add(timeseries("Response time seen from outside", [(m("midpoint_probe_duration_seconds"), "{{probe}}")], unit="s",
                         description="How long the exporter waited for the health endpoint and for a small REST call (who am I). Measured once per round, from where the exporter runs."), 10, 8)
    board.add(stat("Slowest request", m("midpoint_tomcat_global_request_max_seconds"), unit="s", decimals=1,
                   description="The longest request Tomcat has served since midPoint started. It never goes down until a restart."), 4, 4)
    board.add(stat("GC pause", m("midpoint_jvm_gc_pause_seconds_max"), unit="s",
                   thresholds=steps(1, WARNING, 5, CRITICAL, base="text"),
                   description="Longest recent stop-the-world pause of the garbage collector. Every request waits through it."), 4, 4, under=True)

    board.row("Traffic")
    board.add(timeseries("Requests per second", [(REQUESTS, "requests")], unit="reqps"), 8, 7)
    board.add(timeseries("Network traffic of Tomcat", [(rate("midpoint_tomcat_global_received_bytes_total"), "received"),
                                                       (rate("midpoint_tomcat_global_sent_bytes_total"), "sent")], unit="Bps",
                         description="Bytes of request and response bodies per second."), 8, 7)
    board.add(timeseries("User sessions", [(m("midpoint_tomcat_sessions_active_current_sessions"), "active"),
                                           ("%s * 60" % rate("midpoint_tomcat_sessions_created_sessions_total"), "new per minute")],
                         soft_max=5, description="GUI sessions. REST requests authenticate each time and open no session."), 8, 7)

    board.row("Errors")
    for title, expr, description, width in [
            ("Resources down", RESOURCES_DOWN, "Resources whose last availability status is not up, those in maintenance aside.", 5),
            ("Tasks with errors", TASKS_FAILED, "Open tasks whose last run ended with a fatal or partial error.", 5),
            ("Failed items in tasks", ITEMS_FAILED, "Objects the current runs of the tasks failed to process.", 5),
            ("Nodes with problems", NODES_BAD, "Nodes of midPoint that are down or report an error state.", 5),
            ("Failing collectors", COLLECTORS_FAILING, "Parts of the exporter that could not read midPoint. Their panels are empty or stale.", 4)]:
        board.add(stat(title, expr, description=description, thresholds=COUNT_OF_PROBLEMS, colour="value"), width, 4)
    board.add(timeseries("Failed requests", [("(%s) or (%s * 0)" % (ERROR_RATIO, REQUESTS), "share of requests")], unit="percentunit",
                         thresholds=steps(0.01, WARNING, 0.05, CRITICAL, base="transparent"), soft_max=0.1,
                         description="Share of requests answered with status 400 and above."), 12, 7)
    board.add(timeseries("Failed requests per second", [(ERRORS, "failed")], unit="reqps", soft_max=1), 12, 7)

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
    board.add(stat("Users", [(m("midpoint_users", 'status="%s"' % status), status) for status in ["enabled", "disabled", "archived"]],
                   text="value_and_name", description="Users by their effective activation status."), 8, 4)
    for title, expr in [("Roles", m("midpoint_objects", 'type="roles"')),
                        ("Orgs", m("midpoint_objects", 'type="orgs"')),
                        ("Services", m("midpoint_objects", 'type="services"')),
                        ("Resources", m("midpoint_objects", 'type="resources"'))]:
        board.add(stat(title, expr, spark=True), 3, 4)
    board.add(stat("Resources down", RESOURCES_DOWN, thresholds=COUNT_OF_PROBLEMS,
                   description="Resources whose last availability status is not up, those in maintenance aside."), 4, 4)

    board.row("Resources")
    accounts = lambda labels: "sum by (resource) (%s)" % m("midpoint_shadows_by_situation", 'kind="account",%s' % labels)
    board.add(table("Resources", [
        ("Status", "max by (resource) (%s)" % m("midpoint_resource_up"), {"mappings": mapping({1: ("up", GOOD), 0: ("down", CRITICAL)}), "width": 60}),
        ("Maintenance", "max by (resource) (%s)" % m("midpoint_resource_maintenance"), {"mappings": mapping({1: ("yes", WARNING), 0: ("–", "text")}), "width": 100}),
        ("Status since", "max by (resource) (%s) * 1000" % m("midpoint_resource_availability_change_timestamp_seconds"), {"unit": "dateTimeFromNow", "width": 105}),
        ("Accounts", "sum by (resource) (%s)" % m("midpoint_shadows", 'kind="account"'), {"width": 80}),
        ("Linked", accounts('situation="linked"'), {"width": 65}),
        ("Without owner", accounts('situation=~"unlinked|unmatched|disputed"'), {"thresholds": steps(1, WARNING, base="text"), "width": 75}),
        ("Dead", "sum by (resource) (%s)" % m("midpoint_shadows_dead", 'kind="account"'), {"thresholds": steps(1, WARNING, base="text"), "width": 55}),
        ("Entitlements", "sum by (resource) (%s)" % m("midpoint_shadows", 'kind="entitlement"'), {"width": 100}),
    ], key="resource", compact=True, description="Status is what midPoint saw when it last used or tested the resource. Without owner: accounts midPoint found on the resource and could not link to a user (unlinked, unmatched, disputed)."), 17, 8)
    board.add(timeline("Availability of resources", [("max by (resource) (%s)" % m("midpoint_resource_up"), "{{resource}}")], UP_STATES,
                       description="Last known availability status over time."), 7, 8)

    board.row("Accounts and entitlements")
    board.add(timeseries("Shadows by synchronization situation", [("sum by (situation) (%s)" % m("midpoint_shadows_by_situation"), "{{situation}}")],
                         stack=True, description="linked is the healthy state. unlinked, unmatched and disputed wait for a decision about their owner; deleted waits for cleanup."), 8, 8)
    board.add(timeseries("Shadows by resource and object type", [("sum by (resource, kind, intent) (%s)" % m("midpoint_shadows"), "{{resource}}: {{kind}}/{{intent}}")],
                         legend="table", fill=0, description="A sudden drop is a mass deletion, a sudden rise an import or a new source of accounts."), 10, 8)
    board.add(timeseries("Accounts without owner", [("sum by (resource) (%s)" % m("midpoint_shadows_by_situation", 'kind="account",situation=~"unlinked|unmatched|disputed"'), "{{resource}}")],
                         fill=0, soft_max=5, decimals=0, description="Orphaned accounts per resource: a governance finding when the number stays above zero."), 6, 8)

    board.row("Identities")
    board.add(timeseries("Users by status", [(m("midpoint_users"), "{{status}}")], stack=True), 8, 7)
    board.add(timeseries("Objects by type", [(m("midpoint_objects", 'type!~"users|cases|accessCertificationCampaigns"'), "{{type}}")], fill=0, legend="table"), 8, 7)
    board.add(timeseries("Users joining and leaving per day", [("delta(%s[1d])" % m("midpoint_objects", 'type="users"'), "change in a day")],
                         minimum=None, soft_min=-5, soft_max=5, decimals=0, description="Change of the number of users over the last 24 hours."), 8, 7)

    board.row("Approvals and certification")
    board.add(stat("Open cases", m("midpoint_cases_open"), description="Approvals, manual provisioning and correlation cases that are not closed."), 4, 4)
    board.add(stat("Open work items", m("midpoint_work_items_open"), description="Decisions somebody still has to make."), 4, 4)
    board.add(stat("Longest wait", "time() - %s" % m("midpoint_work_item_oldest_open_timestamp_seconds"), unit="dtdurations", decimals=0,
                   no_value="nothing waits", thresholds=steps(3 * 86400, WARNING, 7 * 86400, SERIOUS, base="text"),
                   description="How long the oldest open work item has been waiting for a decision."), 4, 4)
    board.add(timeseries("Open cases and work items", [(m("midpoint_cases_open"), "cases"), (m("midpoint_work_items_open"), "work items")], fill=0, soft_max=5, decimals=0), 6, 8)
    board.add(timeseries("Certification campaigns by state", [(m("midpoint_certification_campaigns"), "{{state}}")], stack=True, soft_max=5, decimals=0), 6, 8)
    return board


def tasks():
    board = Board("midpoint-tasks", "midPoint / Tasks",
                  "Tasks of midPoint: reconciliation, import, live synchronization, recomputation and the system tasks.")
    board.add(stat("Tasks by state", [(m("midpoint_tasks", 'execution_state="%s"' % state), state)
                                      for state in ["running", "runnable", "waiting", "suspended", "closed"]],
                   text="value_and_name", description="Tasks by execution state, subtasks included."), 10, 4)
    board.add(stat("With errors", TASKS_FAILED, thresholds=COUNT_OF_PROBLEMS, description="Open tasks whose last run ended with a fatal or partial error."), 5, 4)
    board.add(stat("Failed items", ITEMS_FAILED, thresholds=COUNT_OF_PROBLEMS, description="Objects the current runs failed to process."), 5, 4)
    board.add(stat("Scheduler", "min(%s)" % m("midpoint_node_scheduler_running"), mappings=mapping({1: ("running", GOOD), 0: ("stopped", CRITICAL)}),
                   description="Whether the task scheduler runs on every node. A stopped scheduler runs no tasks."), 4, 4)

    board.row("Open tasks")
    # Measured at the moment the exporter read the tasks, not now: otherwise a task that runs every
    # five seconds looks a minute late between two readings. Only for tasks that wait for their turn.
    read_at = "scalar(max(%s))" % m("midpoint_exporter_collector_last_success_timestamp_seconds", 'collector="tasks"')
    late = ("((%s - max by (task) (%s)) - max by (task) (%s > 0) > 0) and on (task) (max by (task) (%s) == 1)" %
            (read_at, m("midpoint_task_last_run_finish_timestamp_seconds"), m("midpoint_task_schedule_interval_seconds"),
             m("midpoint_task_execution_state", 'state="runnable"')))
    board.add(table("Tasks", [
        ("State", TASK_STATE, {"mappings": mapping(TASK_STATES), "width": 95}),
        ("Last result", TASK_RESULT, {"mappings": mapping(TASK_RESULTS), "width": 105}),
        ("Last run finished", "max by (task) (%s) * 1000" % m("midpoint_task_last_run_finish_timestamp_seconds"), {"unit": "dateTimeFromNow", "width": 110}),
        ("Took", "max by (task) (%s)" % m("midpoint_task_last_run_duration_seconds"), {"unit": "s", "decimals": 1, "width": 90}),
        ("Every", "max by (task) (%s > 0)" % m("midpoint_task_schedule_interval_seconds"), {"unit": "dtdurations", "width": 95}),
        ("Late by", late, {"unit": "dtdurations", "thresholds": steps(1, WARNING, base="text"), "width": 90}),
        ("Progress", "max by (task) (%s)" % m("midpoint_task_progress"), {"width": 80}),
        ("Items ok", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="success"'), {"width": 70}),
        ("Items failed", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="failure"'), {"thresholds": steps(1, CRITICAL, base="text"), "width": 70}),
        ("Items skipped", "max by (task) (%s)" % m("midpoint_task_items", 'outcome="skip"'), {"width": 75}),
    ], key="task", compact=True, description="Open root tasks. Late by: for a task that has an interval and is ready to run, how much longer than one interval ago its last run finished when the exporter last looked. Item counts are those of the current or last run."), 24, 10)

    board.row("History")
    board.add(timeline("Result of the last run", [(TASK_RESULT, "{{task}}")], TASK_RESULTS,
                       description="For every task, how its last run ended, over time."), 12, 9)
    board.add(timeline("Execution state", [(TASK_STATE, "{{task}}")], TASK_STATE_FILLS), 12, 9)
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
                                      ("%s * 3600" % rate("midpoint_tomcat_sessions_rejected_sessions_total"), "rejected per hour")], fill=0, soft_max=5), 8, 7)

    board.row("Disk and classes")
    board.add(timeseries("Disk", [(m("midpoint_disk_free_bytes"), "free"), (m("midpoint_disk_total_bytes"), "total")], unit="bytes", fill=0,
                         description="The file system of midPoint's working directory."), 12, 7)
    board.add(timeseries("Loaded classes", [(m("midpoint_jvm_classes_loaded_classes"), "classes")], fill=0), 12, 7)
    return board


def exporter():
    board = Board("midpoint-exporter", "midPoint / Exporter",
                  "Health of midpoint-exporter itself: can it read midPoint, what does it cost midPoint, does pushing work.")
    board.add(stat("Exporter", "max(%s)" % m("midpoint_exporter_build_info"), mappings=mapping({1: ("delivering", GOOD)}), no_value="no data",
                   colour="background", description="No data: nothing arrives from the exporter, neither scraped nor pushed."), 3, 4)
    board.add(_legend(stat("Version", m("midpoint_exporter_build_info"), text="name"), "{{version}}"), 3, 4)
    board.add(stat("Login", m("midpoint_exporter_authentication_paused"), mappings=mapping({0: ("accepted", GOOD), 1: ("REFUSED", CRITICAL)}), colour="background",
                   description="REFUSED: midPoint answered 401. The exporter stopped sending its credentials for a while, so that it does not lock its own account. Check the password and whether the user is locked or disabled."), 3, 4)
    board.add(stat("Failing collectors", COLLECTORS_FAILING, thresholds=COUNT_OF_PROBLEMS,
                   description="Parts of the exporter that could not read midPoint. Their panels on the other dashboards are empty."), 5, 4)
    board.add(stat("Requests to midPoint", "sum(%s)" % rate("midpoint_exporter_http_requests_total"), unit="reqps", decimals=2, spark=True,
                   description="What the monitoring costs midPoint. Each request is also a login, which midPoint may record in its audit."), 5, 4)
    board.add(stat("Push queue", m("midpoint_exporter_remote_write_queue_length"), thresholds=steps(3, WARNING, 60, CRITICAL), no_value="pull only",
                   description="Rounds of metrics waiting to be pushed. Above zero for long: the receiver is unreachable."), 5, 4)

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
                         description="success, retry (receiver unreachable or busy) and rejected (receiver refused the data)."), 7, 7)
    board.add(timeseries("Samples pushed per second", [(rate("midpoint_exporter_remote_write_samples_total"), "samples")], fill=0), 7, 7)
    board.add(timeseries("Queue", [(m("midpoint_exporter_remote_write_queue_length"), "rounds waiting")], fill=0, soft_max=5, decimals=0), 6, 7)
    board.add(stat("Dropped", "sum(increase(%s[1d]))" % m("midpoint_exporter_remote_write_dropped_samples_total"), thresholds=COUNT_OF_PROBLEMS, no_value="pull only", decimals=0,
                   description="Samples lost in the last day: the queue was full or the receiver refused them."), 4, 7)
    return board


def server():
    board = Board("midpoint-server", "midPoint / Server",
                  "The machine under a midPoint that runs on a server of its own: file systems, CPU, memory, disks and network, "
                  "from node_exporter. Lists only midPoints whose server delivers these metrics (job midpoint-host).",
                  source="node_uname_info{%s}" % HOST)
    mount = "{{mountpoint}}"
    board.add(stat("Fullest file system", "max(%s)" % HOST_USED, unit="percentunit", decimals=0, thresholds=steps(*DISK_LEVELS), spark=True,
                   description="Used share of the file system that has the least room. Warning at 80 %, critical at 90 %: the levels of the alerts."), 4, 4)
    board.add(stat("CPU busy", HOST_CPU, unit="percentunit", decimals=0, thresholds=steps(0.7, WARNING, 0.9, CRITICAL), spark=True), 4, 4)
    board.add(stat("Memory used", HOST_MEMORY, unit="percentunit", decimals=0, thresholds=steps(0.85, WARNING, 0.95, CRITICAL), spark=True,
                   description="Memory that is not available to programs. The page cache is not counted: the kernel gives it back when asked."), 4, 4)
    board.add(stat("Load per CPU", "%s / scalar(%s)" % (m("node_load1", HOST), HOST_CPUS), decimals=2, thresholds=steps(1, WARNING, 2, CRITICAL), spark=True,
                   description="Above 1 there is more work waiting than CPUs to do it."), 4, 4)
    board.add(stat("CPUs", HOST_CPUS), 4, 4)
    board.add(stat("Up for", "time() - %s" % m("node_boot_time_seconds", HOST), unit="dtdurations", decimals=0), 4, 4)

    board.row("File systems")
    board.add(meters("Used space", [(HOST_USED, mount)], thresholds=steps(*DISK_LEVELS), name_size=14,
                     description="midPoint writes its logs to its home directory and the repository lives in the database: on a server laid out "
                                 "with care those are two file systems of their own, and they are the two that fill up."), 8, 8)
    board.add(timeseries("Used space over time", [(HOST_USED, mount)], unit="percentunit", maximum=1, fill=0, thresholds=steps(*DISK_LEVELS),
                         description="A slope is the thing to look for: a file system that climbs steadily has a date on which it is full."), 8, 8)
    board.add(timeseries("Free space", [(m("node_filesystem_avail_bytes", HOST_DISKS), mount)], unit="bytes", fill=0), 8, 8)

    board.row("CPU and memory")
    board.add(timeseries("CPU by what it does",
                         [("sum by (mode) (%s) / scalar(%s)" % (rate("node_cpu_seconds_total", HOST + ',mode!="idle"'), HOST_CPUS), "{{mode}}")],
                         unit="percentunit", stack=True, maximum=1,
                         description="iowait is time the CPUs stood idle waiting for a disk."), 8, 7)
    board.add(timeseries("Load", [(m("node_load1", HOST), "1 minute"), (m("node_load5", HOST), "5 minutes"),
                                  (m("node_load15", HOST), "15 minutes"), (HOST_CPUS, "CPUs")], fill=0), 8, 7)
    board.add(timeseries("Memory", [("%s - %s" % (m("node_memory_MemTotal_bytes", HOST), m("node_memory_MemAvailable_bytes", HOST)), "used by programs"),
                                    (m("node_memory_Cached_bytes", HOST), "page cache"),
                                    (m("node_memory_MemTotal_bytes", HOST), "installed")], unit="bytes", fill=0,
                         description="The JVM of midPoint and PostgreSQL share this memory when they run on one server."), 8, 7)

    board.row("Disks and network")
    board.add(timeseries("Disk busy", [(rate("node_disk_io_time_seconds_total", HOST_DEVICES), "{{device}}")], unit="percentunit", fill=0,
                         description="Share of time the device had work in progress. dm-… are the logical volumes, which sit on the disks listed next to them."), 8, 7)
    board.add(timeseries("Disk throughput", [(rate("node_disk_read_bytes_total", HOST_DEVICES), "{{device}} read"),
                                             (rate("node_disk_written_bytes_total", HOST_DEVICES), "{{device}} written")], unit="Bps", fill=0), 8, 7)
    board.add(timeseries("Network", [("%s * 8" % rate("node_network_receive_bytes_total", HOST + ',device!="lo"'), "{{device}} in"),
                                     ("%s * 8" % rate("node_network_transmit_bytes_total", HOST + ',device!="lo"'), "{{device}} out")], unit="bps", fill=0), 8, 7)

    # Written by the backup scripts of midpoint-ansible into node_exporter's textfile directory.
    # A server without them shows no data here.
    board.row("Backups")
    # eight tiles in two rows of four: the backups and the log above, the restore test below; narrower tiles cut their titles
    database_age = "time() - %s" % m("midpoint_backup_last_success_timestamp_seconds", HOST + ',part="database"')
    home_age = "time() - %s" % m("midpoint_backup_last_success_timestamp_seconds", HOST + ',part="home"')
    log_age = "time() - (%s > 0)" % m("midpoint_backup_wal_archived_timestamp_seconds", HOST)
    old_backup = steps(26 * 3600, WARNING, 50 * 3600, CRITICAL)
    board.add(stat("Newest database backup", database_age, unit="dtdurations", decimals=0, thresholds=old_backup,
                   description="Age of the newest backup of the database that is in the repository (pgBackRest). One is made every night; "
                               "the alert comes at 26 hours."), 6, 4)
    board.add(stat("Newest keystore backup", home_age, unit="dtdurations", decimals=0, thresholds=old_backup,
                   description="Age of the newest snapshot of the midPoint home (restic): the keystore, config.xml and what else is there. "
                               "Without the keystore the encrypted values in a restored database cannot be read."), 6, 4)
    board.add(stat("Log last shipped", log_age, unit="dtdurations", decimals=0, thresholds=steps(1800, WARNING, 7200, CRITICAL),
                   description="How long ago PostgreSQL last sent a segment of its write-ahead log to the repository. It is what a restore "
                               "right now would lose; with the default settings it stays under five minutes."), 6, 4)
    board.add(stat("Log waiting", m("midpoint_backup_wal_pending_files", HOST), thresholds=steps(3, WARNING, 20, CRITICAL),
                   description="Finished segments of the write-ahead log that have not been sent yet. More than a few means the repository "
                               "cannot be reached, and they take space next to the database."), 6, 4)
    board.add(stat("Restore test", m("midpoint_backup_restore_test_success", HOST),
                   mappings=mapping({1: ("passed", GOOD), 0: ("FAILED", CRITICAL)}),
                   description="Result of the last restore test: the newest backup restored aside, opened by PostgreSQL, checked, and the "
                               "keystore compared with the keys the database names."), 6, 4)
    board.add(stat("Last passed", "time() - %s" % m("midpoint_backup_restore_test_last_success_timestamp_seconds", HOST),
                   unit="dtdurations", decimals=0, thresholds=steps(8 * 86400, WARNING),
                   description="How long ago a restore test last passed. It runs every week."), 6, 4)
    board.add(stat("Database back in", m("midpoint_backup_restore_test_restore_seconds", HOST), unit="dtdurations", decimals=0,
                   description="How long the last restore test took to fetch the backup and replay the log until PostgreSQL opened: "
                               "the part of a recovery that grows with the database."), 6, 4)
    board.add(stat("A restore would have lost", m("midpoint_backup_restore_test_data_age_seconds", HOST), unit="dtdurations", decimals=0,
                   thresholds=steps(1800, WARNING),
                   description="At the last restore test: how much older than the start of the test the newest change in the restored "
                               "database was."), 6, 4)
    board.add(timeseries("Age of the newest backup", [(database_age, "database"), (home_age, "midPoint home")], unit="dtdurations", fill=0,
                         description="A saw: it climbs for a day and drops when the night's backup lands. A tooth that keeps climbing "
                                     "is a night without a backup."), 12, 7)
    board.add(timeseries("Write-ahead log", [(log_age, "since the last segment was shipped")], unit="dtdurations", fill=0,
                         description="Small teeth of a few minutes while the log reaches the repository. A line that climbs is the "
                                     "stretch a restore could not bring back."), 12, 7)
    return board


def all_instances():
    board = Board("midpoint-all-instances", "midPoint / All instances",
                  "Every midPoint the exporters report on, side by side: which are up, which need attention and how they compare. "
                  "Narrow the list by environment, country or any other label; click an instance in the table for its own dashboards.",
                  fleet=True)
    up = fleet(m("midpoint_up"))
    each = lambda expr, how="max": "%s by (instance) (%s)" % (how, fleet(expr))    # a line per midPoint
    row = lambda expr, how="max": "%s by (%s) (%s)" % (how, BY, fleet(expr))       # a table row per midPoint
    total = lambda series: how_many(fleet(series))
    # How many of something each midPoint has, zero included: a midPoint with no problem keeps its line and its cell.
    count_each = lambda series: "count by (instance) (%s) or max by (instance) (%s) * 0" % (fleet(series), up)
    count_row = lambda series: "count by (%s) (%s) or max by (%s) (%s) * 0" % (BY, fleet(series), BY, up)
    line = "{{instance}}"

    board.add(stat("midPoints", "count(%s)" % up), 3, 4)
    board.add(stat("Up", "count(%s == 1) or vector(0)" % up, description="midPoints whose health endpoint answers."), 3, 4)
    board.add(stat("Down", "count(%s == 0) or vector(0)" % up, thresholds=COUNT_OF_PROBLEMS,
                   description="midPoints whose exporter delivers but whose health endpoint does not answer. An exporter that stopped delivering is not here: see the alert MidpointNotReporting."), 3, 4)
    board.add(stat("Resources down", total(RESOURCE_DOWN), thresholds=COUNT_OF_PROBLEMS,
                   description="Resources whose last availability status is not up, those in maintenance aside, over all selected midPoints."), 4, 4)
    board.add(stat("Tasks with errors", total(TASK_FAILED), thresholds=COUNT_OF_PROBLEMS,
                   description="Open tasks whose last run ended with a fatal or partial error, over all selected midPoints."), 4, 4)
    board.add(stat("Node problems", total(NODE_BAD), thresholds=COUNT_OF_PROBLEMS,
                   description="Nodes of midPoint that are down or report an error state, over all selected midPoints."), 4, 4)
    board.add(stat("Users", "sum(%s)" % fleet(m("midpoint_objects", 'type="users"')), spark=True,
                   description="Users managed by the selected midPoints together."), 3, 4)

    dashboards = [("Golden signals", "midpoint-golden-signals"), ("Identity governance", "midpoint-identity-governance"),
                  ("Tasks", "midpoint-tasks"), ("JVM and Tomcat", "midpoint-jvm"), ("Exporter", "midpoint-exporter")]
    problems = {"thresholds": steps(1, CRITICAL, base="text")}
    exporter_state = [{"type": "value", "options": {"0": {"text": "ok", "color": "text", "index": 0}}},
                      {"type": "range", "options": {"from": 1, "to": None, "result": {"text": "failing", "color": CRITICAL, "index": 1}}}]
    board.add(table("Instances", [
        ("Status", row(m("midpoint_up")), {"mappings": mapping(UP_STATES), "width": 85}),
        ("Version", "max by (%s, version) (%s)" % (BY, fleet(m("midpoint_build_info"))), {"label": "version", "width": 75}),
        ("Up for", row(m("midpoint_process_uptime_seconds")), {"unit": "dtdurations", "decimals": 0, "width": 90}),
        ("Response time", row(LATENCY), {"unit": "s", "decimals": 0, "width": 90, "thresholds": steps(1, WARNING, 3, CRITICAL, base="text")}),
        ("Failed requests", row(ERROR_RATIO), {"unit": "percentunit", "decimals": 1, "width": 85, "thresholds": steps(0.01, WARNING, 0.05, CRITICAL, base="text")}),
        ("Fullest pool", "max by (%s) (%s)" % (BY, fleet(ANY_POOL)), {"unit": "percentunit", "decimals": 0, "width": 75, "thresholds": steps(0.7, WARNING, 0.85, CRITICAL, base="text")}),
        ("Nodes down", count_row(NODE_BAD), dict(problems, width=70)),
        ("Resources down", count_row(RESOURCE_DOWN), dict(problems, width=95)),
        ("Failed tasks", count_row(TASK_FAILED), dict(problems, width=70)),
        ("Users", row(m("midpoint_objects", 'type="users"')), {"width": 70}),
        ("Exporter", count_row(COLLECTOR_FAILING), {"mappings": exporter_state, "width": 85}),
    ], key=[("instance", "midPoint")] + [(label, label, 75) for label, _ in GROUPS], sort=("Status", False), compact=True,
        links=[(name, "/d/%s?var-instance=${__value.raw}&var-datasource=${datasource}&${__url_time_range}" % uid) for name, uid in dashboards],
        description="One row per midPoint, the ones that are down first. Response time and failed requests are averages over %s; "
                    "fullest pool is the highest of threads, connections, heap, CPU, open files and disk. "
                    "Nodes down counts nodes that are down or in an error state, failed tasks those whose last run ended with an error. "
                    "Exporter failing: it could not read a part of this midPoint, so cells of the row may be empty. "
                    "Click the name of a midPoint for its own dashboards." % WINDOW), 24, 7)
    board.add(timeline("Availability", [(each(m("midpoint_up")), line)], UP_STATES,
                       description="Health of each midPoint over time. A gap means its exporter delivered nothing."), 24, 5)

    compare = lambda title, expr, description="", **options: timeseries(
        title, [(expr, line)], description=description, legend="table", fill=0, by_name=True, **options)

    board.row("Latency")
    board.add(compare("Average response time", each(LATENCY), unit="s",
                      description="Time spent on requests divided by their number, over %s." % WINDOW), 12, 8)
    board.add(compare("Response time seen from outside", each(m("midpoint_probe_duration_seconds", 'probe="health"')), unit="s",
                      description="How long each exporter waited for the health endpoint of its midPoint. It includes the network between the two."), 12, 8)

    board.row("Traffic")
    board.add(compare("Requests per second", each(REQUESTS, "sum"), unit="reqps",
                      description="HTTP requests served by Tomcat, GUI and REST together, the exporter's own included."), 12, 8)
    board.add(compare("User sessions", each(m("midpoint_tomcat_sessions_active_current_sessions")), soft_max=5, decimals=0,
                      description="Active GUI sessions."), 12, 8)

    board.row("Errors")
    board.add(compare("Failed requests", "(%s) or (%s * 0)" % (each(ERROR_RATIO), each(REQUESTS, "sum")), unit="percentunit",
                      thresholds=steps(0.01, WARNING, 0.05, CRITICAL, base="transparent"), soft_max=0.1,
                      description="Share of requests answered with status 400 and above."), 8, 8)
    board.add(compare("Tasks with errors", count_each(TASK_FAILED), soft_max=4, decimals=0,
                      description="Open tasks whose last run ended with a fatal or partial error."), 8, 8)
    board.add(compare("Resources down", count_each(RESOURCE_DOWN), soft_max=4, decimals=0,
                      description="Resources whose last availability status is not up, those in maintenance aside."), 8, 8)

    board.row("Saturation")
    board.add(compare("Fullest pool", "max by (instance) (%s)" % fleet(ANY_POOL), unit="percentunit", maximum=1,
                      thresholds=steps(0.85, CRITICAL, base="transparent"),
                      description="The highest of: Tomcat threads busy, Tomcat connections, JVM heap, CPU of the JVM, open files, disk. Which one it is shows on Golden signals of that midPoint."), 8, 8)
    board.add(compare("JVM heap used", each(HEAP), unit="percentunit", maximum=1), 8, 8)
    board.add(compare("CPU of the JVM", each(CPU), unit="percentunit", maximum=1), 8, 8)

    board.row("Identities")
    board.add(compare("Users", each(m("midpoint_objects", 'type="users"'))), 8, 8)
    board.add(compare("Accounts on resources", each(m("midpoint_shadows", 'kind="account"'), "sum"),
                      description="Account shadows over all resources of a midPoint."), 8, 8)
    board.add(compare("Open work items", each(m("midpoint_work_items_open")), soft_max=5, decimals=0,
                      description="Decisions somebody still has to make."), 8, 8)

    board.row("Monitoring")
    board.add(compare("Failing collectors", count_each(COLLECTOR_FAILING), soft_max=6, decimals=0,
                      description="Parts of midPoint an exporter could not read. Above zero, the other panels miss data of that midPoint."), 12, 8)
    board.add(compare("Age of the data", "time() - %s" % each(m("midpoint_exporter_collector_last_success_timestamp_seconds", 'collector="probe"')), unit="s",
                      description="Time since each exporter last completed a round. A midPoint that pushes shows its push interval here; a line that climbs is an exporter that cannot deliver."), 12, 8)
    return board


BOARDS = [all_instances, golden_signals, identity_governance, tasks, jvm, server, exporter]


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
