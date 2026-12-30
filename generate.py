#!/usr/bin/env python3
"""Generates the Grafana dashboards for midPoint from the definitions below.

    python3 generate.py            writes dashboards/*.json and the copies inside the Helm chart
                                   (dashboards, alert rules, the automation exporter)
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
# Files the chart carries a copy of, besides the dashboards: (the one to edit, its copy in the chart).
COPIES = [(ROOT / "alerts" / "midpoint.rules.yml", CHART / "rules" / "midpoint.rules.yml"),
          (ROOT / "exporters" / "automation_exporter.py", CHART / "files" / "automation_exporter.py")]

DS = {"type": "prometheus", "uid": "${datasource}"}
# The logs come from Loki; only the dashboard of logs asks it.
LOGS = {"type": "loki", "uid": "${logs}"}
# Whether the dashboards of metrics know about the logs: marks on their graphs where the log holds an error,
# counts from the log next to the metrics, links into the dashboard of logs. Everything is generated twice,
# with and without: in a Grafana without Loki each of these would be a failed query or a dead link.
LINKED = True

# Labels the midPoints are grouped by, besides `instance`: (label, title of its filter). Every
# dashboard gets a filter for each of them. The chart of midpoint-exporter sets them from its
# `labels`. For a fleet that is grouped differently, change the list and run this script again.
GROUPS = [("env", "Environment"), ("country", "Country")]

# One midPoint: what the dashboards about a single instance select. There is no `job` in it, so
# that it does not matter how a midPoint delivers its metrics or what its scrape job is called.
SEL = 'instance="$instance"'
# Every midPoint the filters let through: what the dashboards of all instances select. Their variable
# is `midpoints` and not `instance`: the links between the dashboards carry every variable along by its
# name, and "All" or two midPoints handed to a dashboard about one would leave that one empty.
MANY = "midpoints"
# The free filters by any label on the dashboard of logs; see Board.variables().
LOG_FILTERS = "log_filters"
FLEET = ",".join(['%s=~"$%s"' % (label, label) for label, _ in GROUPS] + ['instance=~"$%s"' % MANY])
# The same for LogQL. Loki wants one matcher that an empty value cannot pass, and the logs of whatever else
# shares the Loki carry no instance: both are what the last matcher is for.
FLEET_LOGS = FLEET + ', instance=~".+"'
# One midPoint on the dashboard of logs, where the list of midPoints comes from Loki and is empty while Loki
# holds no logs: with nothing chosen Loki would refuse the selector, with the second matcher it finds nothing.
# A pattern and not an equality: an address that still says "All" or names two midPoints (a bookmark from
# a dashboard of all instances) then shows the logs of all of them; the list of midPoints is read once, so
# this dashboard would never correct such a value itself. The names go in as they are, joined by "|": a dot
# in a name then stands for any character, which finds the same midPoint, while an escaped dot would not
# survive the free filters, with which Grafana writes the selector anew in double quotes.
ONE_LOGS = 'instance=~"${instance:pipe}", instance=~".+"'
# A row of a table of midPoints: the instance and the labels it is grouped by.
BY = ", ".join(["instance"] + [label for label, _ in GROUPS])

# Rates are taken over a fixed window: the exporter reads midPoint once a minute by default, so
# Grafana's $__rate_interval (made for 15-30 s scrapes) would often hold a single sample.
WINDOW = "5m"

# Status colours mean good or bad and nothing else. Series get Grafana's own palette.
GOOD, WARNING, SERIOUS, CRITICAL, NEUTRAL = "#0aac23", "#fbb315", "#f18a59", "#dc3c3d", "#8e8e8e"
# A single series that is neither good nor bad, where Grafana's palette would hand out a status colour.
SERIES = "#5794f2"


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
               legend="list", fill=8, overrides=None, thresholds=None, soft_max=None, soft_min=None, by_name=False,
               bars=False, step=None, no_data=None):
    """A trend. One unit per panel: two measures of different scale get two panels.

    soft_max: the top of the axis while the values stay below it. For what is zero when all is
    well: without it Grafana draws a flat zero on an axis that runs to 100.
    by_name: a series keeps its colour whichever other series are drawn. For panels that compare
    midPoints: an instance has the same colour in every panel and under every filter.
    bars: a count per stretch of time and not a level: one bar per step, drawn after its timestamp.
    step: the smallest step of the queries ("1d" for a bar per day).
    no_data: what the panel says when the queries return nothing.
    """
    custom = {"drawStyle": "line", "lineWidth": 1, "fillOpacity": 30 if stack else fill, "showPoints": "never",
              "spanNulls": False, "lineInterpolation": "linear", "axisPlacement": "auto",
              "stacking": {"mode": "normal" if stack else "none", "group": "A"}}
    if bars:
        custom.update({"drawStyle": "bars", "barAlignment": 1, "lineWidth": 0, "fillOpacity": 85, "barWidthFactor": 0.9})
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
    if no_data:
        defaults["noValue"] = no_data
    calcs = ["lastNotNull", "max"] if legend == "table" else []
    made = panel("timeseries", title, description, queries,
                 fieldConfig={"defaults": defaults, "overrides": overrides or []},
                 options={"legend": {"displayMode": legend, "placement": "bottom", "showLegend": True, "calcs": calcs},
                          "tooltip": {"mode": "multi", "sort": "desc"}})
    if step:
        made["interval"] = step
    return made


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


def timeline(title, queries, states, description="", no_data=None):
    """A state over time, one row per series. states: {number: (text, colour)}

    The colour mode must not be "thresholds": with it Grafana turns numbers into threshold
    ranges before the value mappings see them, and every state gets the base colour.
    """
    defaults = {"custom": {"fillOpacity": 85, "lineWidth": 0}, "mappings": mapping(states),
                "color": {"mode": "fixed", "fixedColor": NEUTRAL}}
    if no_data:
        defaults["noValue"] = no_data
    return panel("state-timeline", title, description, queries,
                 fieldConfig={"defaults": defaults, "overrides": []},
                 options={"mergeValues": True, "showValue": "never", "alignValue": "left", "rowHeight": 0.8,
                          "legend": {"showLegend": True, "displayMode": "list", "placement": "bottom"},
                          "tooltip": {"mode": "single"}})


def table(title, columns, key, description="", sort=None, links=None, compact=False, no_data=None):
    """One row per combination of the labels in `key`, one column per query.

    key: a label, or a list of labels and (label, header) pairs.
    columns: list of (header, expression, properties); properties is a dict with any of unit,
    decimals, mappings, thresholds (colours the text of the cell), width, label: show this
    label of the result (a version, say) instead of its value, and logs: the expression is LogQL
    and goes to Loki (its result needs the labels of `key` to land in the right rows).
    links: what a click on a cell of the first key column offers, a list of (title, url).
    compact: many columns: headers wrap, columns may get narrow, no filter icon in the headers.
    no_data: what the panel says when no query returns a row (and what an empty cell shows).
    """
    keys = [(item, item, None) if isinstance(item, str) else (tuple(item) + (None,))[:3]
            for item in ([key] if isinstance(key, str) else key)]
    queries, overrides, hidden, mixed = [], [], {"Time": True}, False
    rename = {label: header for label, header, _ in keys if label != header}
    order = {label: index for index, (label, _, _) in enumerate(keys)}
    for _, header, width in keys:
        if width:
            overrides.append({"matcher": {"id": "byName", "options": header}, "properties": [{"id": "custom.width", "value": width}]})
    for index, (header, expr, properties) in enumerate(columns):
        ref = chr(ord("A") + index)
        queries.append(target(expr, ref=ref, instant=True, table=True))
        field, properties = "Value #" + ref, dict(properties)
        if properties.pop("logs", False):
            asks_logs(queries[-1])
            mixed = True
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
    if mixed:
        made["datasource"] = {"type": "datasource", "uid": "-- Mixed --"}
    if compact:
        made["fieldConfig"]["defaults"]["custom"].update({"filterable": False, "minWidth": 50, "wrapHeaderText": True})
    if no_data:
        made["fieldConfig"]["defaults"]["noValue"] = no_data
    if sort:
        made["options"]["sortBy"] = [{"displayName": sort[0], "desc": sort[1]}]
    if description:
        made["description"] = description
    return made


def asks_logs(query):
    """The query goes to Loki and not to Prometheus: LogQL."""
    instant = query.pop("instant")
    query.pop("range")
    query.update({"datasource": LOGS, "queryType": "instant" if instant else "range"})
    return query


def from_logs(made):
    """The panel asks Loki and not Prometheus: the same panel, queries in LogQL."""
    made["datasource"] = LOGS
    for query in made["targets"]:
        asks_logs(query)
    return made


def logs_url(instance, levels=(), source="", search="", time="${__url_time_range}"):
    """A link into the dashboard of logs: which midPoint, and what of its logs.

    instance, search: a name, or a variable of the link (${__value.raw} is the cell that was clicked).
    time: the time range of the dashboard the link is on; "" opens the logs with their own.
    """
    url = "/d/midpoint-logs?var-instance=%s&var-datasource=${datasource}&var-logs=${logs}" % instance
    url += "".join("&var-level=" + level for level in levels)
    if source:
        url += "&var-source=" + source
    if search:
        url += "&var-search=" + search
    return url + ("&" + time if time else "")


def named(what):
    """What a click on the name of a task or a resource offers: the records of midPoint's log that hold the name.

    midPoint writes both by name: Task(id:..., name:Cleanup, oid:...) and resource:oid(name).
    """
    if not LINKED:
        return None
    return [("Records in the log that name this %s" % what, logs_url("${instance}", source="midpoint", search="${__value.raw}"))]


def records(title, expr, description=""):
    """The log records themselves, newest first."""
    made = {"type": "logs", "title": title, "datasource": LOGS,
            "targets": [{"refId": "A", "expr": expr, "datasource": LOGS, "editorMode": "code", "queryType": "range",
                         "maxLines": 1000}],
            "options": {"showTime": True, "showLabels": False, "showCommonLabels": False, "wrapLogMessage": True,
                        "prettifyLogMessage": False, "enableLogDetails": True, "dedupStrategy": "none",
                        "sortOrder": "Descending"}}
    if description:
        made["description"] = description
    return made


def coloured(made, colours):
    """Several values in one stat, each with its own meaning. colours: {legend: thresholds}"""
    for name, thresholds in colours.items():
        made["fieldConfig"]["overrides"].append({"matcher": {"id": "byName", "options": name},
                                                 "properties": [{"id": "thresholds", "value": thresholds}]})
    return made


def text(content):
    return {"type": "text", "title": "", "options": {"mode": "markdown", "content": content}, "transparent": True}


class Board:
    """Places panels on Grafana's 24-column grid, left to right, row by row.

    fleet: the dashboard is about all midPoints: its variable for them is `midpoints` and takes several values.
    source: the series whose labels fill the filters. Every midPoint has `midpoint_up`; a dashboard
    about something only some of them deliver names a series of that, so that the list of
    midPoints does not offer those it has nothing to show for.
    """

    def __init__(self, uid, title, description, fleet=False, source="midpoint_up", since="now-6h", menu=False, logs=False):
        """since: the time range the dashboard opens with.
        menu: the other dashboards as one menu and not a link each, which leaves room for links of your own.
        logs: the dashboard asks Loki: it gets the data source of the logs and filters by source, level and text.
        """
        self.uid, self.title, self.description, self.fleet, self.source = uid, title, description, fleet, source
        self.since, self.menu, self.logs = since, menu, logs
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
        def from_loki(made, refresh=2):
            made.update({"datasource": LOGS, "query": made["definition"], "refresh": refresh})
            return made
        groups = ",".join('%s=~"$%s"' % (label, label) for label, _ in GROUPS)
        if self.logs:
            # The midPoints on offer are those whose logs Loki holds, and not all that Prometheus knows: the
            # dashboard then opens on a midPoint that has logs to show. One that sends none is still reachable
            # by a link from another dashboard, which names it, and shows that there is nothing.
            for label, title in GROUPS:
                made.append(from_loki(query(label, title, 'label_values({instance=~".+"}, %s)' % label, True)))
            # Read when the dashboard opens and not with every change of the time range: Loki lists what
            # logged within the range, so a look at a quiet minute would otherwise drop the chosen midPoint
            # from the list and move the dashboard to another one.
            made.append(from_loki(query("instance", "midPoint", 'label_values({instance=~".+", %s}, instance)' % groups,
                                        False), refresh=1))
        else:
            for label, title in GROUPS:
                made.append(query(label, title, "label_values(%s, %s)" % (self.source, label), True))
            if "{" in self.source:
                members = self.source.replace("}", "," + groups + "}")
            else:
                members = "%s{%s}" % (self.source, groups)
            if self.fleet:
                made.append(query(MANY, "midPoints", "label_values(%s, instance)" % members, True))
            else:
                made.append(query("instance", "midPoint", "label_values(%s, instance)" % members, False))
        if self.logs or LINKED:
            # Shown where the logs are the subject; elsewhere it only says which Loki the marks, the counts
            # and the links mean, and travels along in the links between the dashboards.
            made.insert(1, {"name": "logs", "label": "Logs", "type": "datasource", "query": "loki",
                            "refresh": 1, "hide": 0 if self.logs else 2, "multi": False, "includeAll": False,
                            "options": [], "current": {}})
        if self.logs:
            made.append(from_loki(query("source", "Source", 'label_values({%s}, source)' % ONE_LOGS, True)))
            # The levels are a fixed list and not what Loki holds in the time range: a link that asks for
            # errors must show none where there are none, and not fall back to everything.
            levels = [name for name, _ in LOG_LEVELS if name != "none"]
            made.append({"name": "level", "label": "Level", "type": "custom", "query": ",".join(levels), "multi": True,
                         "includeAll": True, "allValue": ".*", "hide": 0,
                         "options": [{"selected": True, "text": "All", "value": "$__all"}]
                                    + [{"selected": False, "text": name, "value": name} for name in levels],
                         "current": {"selected": True, "text": ["All"], "value": ["$__all"]}})
            made.append({"name": "search", "label": "Text", "type": "textbox", "query": "", "hide": 0,
                         "options": [{"selected": True, "text": "", "value": ""}], "current": {"selected": True, "text": "", "value": ""}})
        # Any other label, without a variable of its own: Grafana adds the chosen matchers to every query.
        # Under a name of its own on the logs: a filter by a label of the metrics, carried along by a link,
        # is a label no record has, and would leave the dashboard of logs empty (and the other way round).
        made.append({"name": LOG_FILTERS if self.logs else "filters", "label": "Filters", "type": "adhoc",
                     "datasource": LOGS if self.logs else DS, "filters": [], "hide": 0})
        return made

    def marks(self):
        """What is drawn across every graph of the dashboard, each with a switch in the top bar."""
        made = [{"builtIn": 1, "datasource": {"type": "grafana", "uid": "-- Grafana --"}, "enable": True,
                 "hide": True, "iconColor": "rgba(0, 211, 255, 1)", "name": "Annotations & Alerts", "type": "dashboard"}]
        if self.logs:
            # On the logs: when an alert of this midPoint was firing. What did the log say then?
            made.append({"name": "Alerts", "datasource": DS, "enable": True, "hide": False, "iconColor": WARNING,
                         "expr": 'ALERTS{alertstate="firing",alertname=~"Midpoint.*",severity=~"critical|warning",%s}' % SEL,
                         "step": "1m", "titleFormat": "{{alertname}}", "textFormat": "{{severity}}", "tagKeys": "severity",
                         "useValueForTime": False})
        elif LINKED and not self.fleet:
            # On the metrics: where the log of this midPoint or of its server holds an error. The start of
            # the record is enough to tell what it is; the dashboard of logs has all of it.
            made.append({"name": "Errors in the log", "datasource": LOGS, "enable": True, "hide": False, "iconColor": CRITICAL,
                         "expr": '{%s, level=~"ERROR|FATAL"} | line_format "{{ __line__ | trunc 600 }}"' % SEL,
                         "maxLines": 100, "instant": False, "titleFormat": "{{level}} in the log of {{source}}",
                         "tagKeys": "source,level"})
        return made

    def json(self):
        for index, made in enumerate(self.panels):
            made["id"] = index + 1
        return {
            "uid": self.uid, "title": self.title, "description": self.description, "tags": ["midpoint"],
            "timezone": "browser", "editable": True, "graphTooltip": 1, "refresh": "1m",
            "time": {"from": self.since, "to": "now"}, "schemaVersion": 39, "version": 1,
            "annotations": {"list": self.marks()},
            "links": [{"type": "dashboards", "title": "Dashboards" if self.menu else "midPoint", "tags": ["midpoint"],
                       "asDropdown": self.menu, "includeVars": True, "keepTime": not self.menu, "targetBlank": False,
                       "icon": "external link"}],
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
    wide = 8 if LINKED else 12
    board.add(timeseries("Failed requests", [("(%s) or (%s * 0)" % (ERROR_RATIO, REQUESTS), "share of requests")], unit="percentunit",
                         thresholds=steps(0.01, WARNING, 0.05, CRITICAL, base="transparent"), soft_max=0.1,
                         description="Share of requests answered with status 400 and above."), wide, 7)
    board.add(timeseries("Failed requests per second", [(ERRORS, "failed")], unit="reqps", soft_max=1), wide, 7)
    if LINKED:
        loud = ("WARN", "ERROR", "FATAL")
        said = 'sum by (level) (count_over_time({%s, level=~"%s"}[$__auto]))' % (SEL, "|".join(loud))
        made = from_logs(timeseries("Warnings and errors in the log", [(said, "{{level}}")], bars=True, stack=True, decimals=0,
                                    no_data="No warning or error in the log in this time range, or no logs of this midPoint.",
                                    overrides=[{"matcher": {"id": "byName", "options": name},
                                                "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]}
                                               for name, colour in LOG_LEVELS if name in loud],
                                    description="What midPoint and the server under it wrote at the levels WARN, ERROR and FATAL, "
                                                "a bar per step of time. A request can fail without a line in the log, and the "
                                                "log can fill with errors while every request is answered: read both. "
                                                "The link in the title opens these records."))
        made["links"] = [{"title": "Open these records", "url": logs_url("${instance}", levels=loud)}]
        board.add(made, wide, 7)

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
    ], key="resource", compact=True, links=named("resource"), description="Status is what midPoint saw when it last used or tested the resource. Without owner: accounts midPoint found on the resource and could not link to a user (unlinked, unmatched, disputed)."), 17, 8)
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
    ], key="task", compact=True, links=named("task"), description="Open root tasks. Late by: for a task that has an interval and is ready to run, how much longer than one interval ago its last run finished when the exporter last looked. Item counts are those of the current or last run."), 24, 10)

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


# ------------------------------------------------------------------------------------------------
# the home page: alerts as Prometheus keeps them
# ------------------------------------------------------------------------------------------------

# The series ALERTS exists while an alert is pending or firing, with the labels of the alert. Only
# the alerts of this repository (their names start with Midpoint) and only warnings and criticals:
# an info alert tells something, it does not ask for anything.
def alerts(severity="critical|warning", shifted=""):
    return 'ALERTS{alertstate="firing",alertname=~"Midpoint.*",severity=~"%s",%s}%s' % (severity, FLEET, shifted)


# Counted over the time range of the dashboard, a minute at a time: `[$__range:1m]`.
RANGE = "[$__range:1m]"
# An incident: a stretch of time in which a midPoint has at least one such alert firing. Alerts that
# overlap on one midPoint make one incident; it starts in the minute that follows a quiet one.
IN_INCIDENT = "count by (instance) (%s)" % alerts()
INCIDENT_STARTED = "(%s unless count by (instance) (%s))" % (IN_INCIDENT, alerts(shifted=" offset 1m"))


def fired(severity="critical|warning"):
    """An alert that fires now and did not a minute ago: one per time it started firing."""
    return "(%s unless %s)" % (alerts(severity), alerts(severity, " offset 1m"))


# What an alert is about besides its midPoint: whichever of these labels it has.
ABOUT = ["resource", "task", "node", "mountpoint", "collector", "part"]


def about(series):
    return 'label_join(%s, "what", " ", %s)' % (series, ", ".join('"%s"' % label for label in ABOUT))


SEVERITIES = {2: ("critical", CRITICAL), 1: ("warning", WARNING)}


# The automation next to the midPoints (Ascender), from exporters/automation_exporter.py.
# Its counts are what the database holds: they grow by one with every run and drop when old jobs
# are cleaned up. So a number of runs in a stretch of time is the growth added up minute by
# minute, drops left out. The last value is held for ten minutes and taken by automation, not by
# pod: a run that ends while the exporter's pod is being replaced is counted when the new one
# reports. These series are not about one midPoint and carry no label of one.
def runs(labels="", by="", stretch=RANGE):
    held = "max by (job, namespace, kind, template, status) (last_over_time(automation_runs%s[10m]%%s))" % ("{%s}" % labels if labels else "")
    return "sum%s (sum_over_time(clamp_min(%s - %s, 0)%s))" % (" by (%s)" % by if by else "", held % "", held % " offset 1m", stretch)


RUN_FAILED = 'status=~"failed|error"'


def home():
    board = Board("midpoint-home", "midPoint / Home",
                  "The page to keep open: is anything wrong right now, what happened lately, can we recover, are we running out of "
                  "room, and does the monitoring itself work. Everything that counts something counts over the time range chosen "
                  "top right; the tiles in the first row show the state at its end.",
                  fleet=True, since="now-7d", menu=True)
    up = "max by (instance) (%s)" % fleet(m("midpoint_up"))
    up_row = "max by (%s) (%s)" % (BY, fleet(m("midpoint_up")))
    row = lambda expr, how="max": "%s by (%s) (%s)" % (how, BY, fleet(expr))
    # What is known per instance only (alerts do not all carry the grouping labels) as a row of the table of midPoints.
    labelled = lambda expr: "(%s) * on (instance) group_left (%s) (%s * 0 + 1) or %s * 0" % (
        expr, ", ".join(label for label, _ in GROUPS), up_row, up_row)
    silent = "count(max by (instance) (max_over_time(%s[1d])) unless %s)" % (fleet(m("midpoint_up")), up)
    # Share of the minutes, since a midPoint was first seen in the time range, in which it was up. A
    # minute without data counts as down: a midPoint nobody can see is not known to work.
    available = lambda series: ("clamp_max(sum_over_time((%s)%s) / ((time() - time() %% 60 - min_over_time((%s * 0 + time())%s)) / 60 + 1), 1)"
                                % (series, RANGE, series, RANGE))
    slo = steps(0.99, WARNING, 0.999, "text", base=CRITICAL)
    incident = ("An incident is a stretch of time in which a midPoint had at least one warning or critical alert firing. "
                "Alerts that overlap on one midPoint make one incident. ")

    worst = " or ".join(["(count(%s) * 0 + 2)" % alerts("critical"), "(count(%s == 0) * 0 + 2)" % up,
                         "(count(%s) * 0 + 1)" % alerts("warning"), "(%s * 0 + 1)" % silent, "vector(0)"])
    board.add(stat("State", worst, colour="background",
                   mappings=mapping({0: ("ALL CLEAR", GOOD), 1: ("WARNING", WARNING), 2: ("CRITICAL", CRITICAL)}),
                   description="CRITICAL: a critical alert is firing or a midPoint is down. WARNING: a warning is firing or a midPoint "
                               "stopped delivering metrics. It needs the alert rules of this repository in the same Prometheus; "
                               "without them only the midPoints that are down or silent show here."), 3, 4)
    board.add(coloured(stat("Firing now", [("count(%s) or vector(0)" % alerts("critical"), "critical"),
                                           ("count(%s) or vector(0)" % alerts("warning"), "warning")], text="value_and_name",
                            description="Alerts about midPoint that are firing, by severity. They are listed below."),
                       {"critical": steps(1, CRITICAL, base="text"), "warning": steps(1, WARNING, base="text")}), 4, 4)
    board.add(coloured(stat("midPoints", [("count(%s == 1) or vector(0)" % up, "up"), ("count(%s == 0) or vector(0)" % up, "down"),
                                          ("%s or vector(0)" % silent, "silent")], text="value_and_name",
                            description="up: the health endpoint answers. down: the exporter delivers and the health endpoint does not "
                                        "answer. silent: metrics came within the last day and do not come now."),
                       {"down": steps(1, CRITICAL, base="text"), "silent": steps(1, WARNING, base="text")}), 5, 4)
    board.add(stat("Incidents", "sum(count_over_time(%s%s)) or vector(0)" % (INCIDENT_STARTED, RANGE), decimals=0,
                   description=incident + "This is how many started in the time range."), 4, 4)
    board.add(stat("Availability", "avg(%s)" % available(up), unit="percentunit", decimals=2, thresholds=slo,
                   description="Share of the time range in which the health endpoint answered, averaged over the midPoints. A minute "
                               "without metrics counts as down. A midPoint that appeared during the time range is measured from then on. "
                               "Red below 99 %, amber below 99.9 %."), 4, 4)
    board.add(stat("Last incident", "max(max_over_time(timestamp(%s)%s)) * 1000" % (alerts(), RANGE), unit="dateTimeFromNow",
                   no_value="none", description="When an alert was last firing. During an incident: a few seconds ago."), 4, 4)

    since = "%s and ignoring (alertstate) %s" % ('ALERTS_FOR_STATE{alertname=~"Midpoint.*",severity=~"critical|warning",%s}' % FLEET, alerts())
    firing = table("Firing now", [
        ("Severity", "max by (instance, alertname, what) (%s * 2 or %s)" % (about(alerts("critical")), about(alerts("warning"))),
         {"mappings": mapping(SEVERITIES), "width": 110}),
        ("Since", "max by (instance, alertname, what) (%s) * 1000" % about(since), {"unit": "dateTimeFromNow", "width": 170}),
    ], key=[("instance", "midPoint", 260), ("alertname", "Alert", 320), ("what", "About")], sort=("Severity", True),
        no_data="Nothing is firing.", compact=True,
        links=[("Golden signals", "/d/midpoint-golden-signals?var-instance=${__value.raw}&var-datasource=${datasource}"),
               ("Server", "/d/midpoint-server?var-instance=${__value.raw}&var-datasource=${datasource}"),
               ("Tasks", "/d/midpoint-tasks?var-instance=${__value.raw}&var-datasource=${datasource}")]
        + ([("Logs: warnings and errors", logs_url("${__value.raw}", levels=("WARN", "ERROR", "FATAL"), time=""))] if LINKED else []),
        description="Warning and critical alerts that are firing. About: the resource, task, node, file system, collector or part of "
                    "the backup the alert is about. Since: when the condition began to hold, which is earlier than the notification "
                    "by the waiting time of the alert. Click a midPoint for its dashboards.")
    board.add(firing, 24, 5)

    dashboards = [("Golden signals", "midpoint-golden-signals"), ("Server", "midpoint-server"), ("Tasks", "midpoint-tasks"),
                  ("Identity governance", "midpoint-identity-governance"), ("JVM and Tomcat", "midpoint-jvm"), ("Exporter", "midpoint-exporter")]
    backup_age = "time() - %s" % m("midpoint_backup_last_success_timestamp_seconds", HOST)
    board.add(table("midPoints", [
        ("Status", up_row, {"mappings": mapping(UP_STATES), "width": 70}),
        ("Alerts", labelled(IN_INCIDENT), {"thresholds": steps(1, CRITICAL, base="text"), "width": 65}),
        ("Availability", available(up_row), {"unit": "percentunit", "decimals": 2, "thresholds": slo, "width": 100}),
        ("Incidents", labelled("sum by (instance) (count_over_time(%s%s))" % (INCIDENT_STARTED, RANGE)), {"width": 85}),
        ("Restarts", row("resets(%s[$__range])" % m("midpoint_process_uptime_seconds"), "sum"), {"width": 80}),
    ] + ([
        ("Log errors", 'sum by (%s) (count_over_time({%s, level=~"ERROR|FATAL"}[$__range]))' % (BY, FLEET_LOGS),
         {"logs": True, "decimals": 0, "thresholds": steps(1, SERIOUS, base="text"), "width": 70,
          "links": [{"title": "These records", "url": logs_url("${__data.fields.midPoint}", levels=("ERROR", "FATAL"))}]}),
    ] if LINKED else []) + [
        ("Version", "max by (%s, version) (%s)" % (BY, fleet(m("midpoint_build_info"))), {"label": "version", "width": 75}),
        ("Up for", row(m("midpoint_process_uptime_seconds")), {"unit": "dtdurations", "decimals": 0, "width": 90}),
        ("Fullest disk", "%s or %s" % (row(HOST_USED), row(DISK)),
         {"unit": "percentunit", "decimals": 0, "thresholds": steps(*DISK_LEVELS, base="text"), "width": 75}),
        ("Newest backup", row(backup_age),
         {"unit": "dtdurations", "decimals": 0, "thresholds": steps(26 * 3600, WARNING, 50 * 3600, CRITICAL, base="text"), "width": 105}),
        ("Restore test", row(m("midpoint_backup_restore_test_success", HOST)),
         {"mappings": mapping({1: ("passed", "text"), 0: ("FAILED", CRITICAL)}), "width": 80}),
    ], key=[("instance", "midPoint")] + [(label, label, 75) for label, _ in GROUPS], sort=("Alerts", True), compact=True,
        links=[(name, "/d/%s?var-instance=${__value.raw}&var-datasource=${datasource}" % uid) for name, uid in dashboards]
        + ([("Logs", logs_url("${__value.raw}", time=""))] if LINKED else []),
        description="One row per midPoint, those with alerts first. Alerts: warning and critical alerts firing now. Availability, "
                    "incidents and restarts are counted over the time range. " + (
                        "Log errors: records at the levels ERROR and FATAL in the logs of the midPoint and of its server, "
                        "in the time range; empty where there was none or where no logs arrive. Click the number for the records. "
                        if LINKED else "") + "Fullest disk: on a server of its own the fullest file "
                    "system, otherwise the disk under the home of midPoint. Newest backup and restore test: only where the server "
                    "reports its backups. Click the name of a midPoint for its own dashboards."), 24, 6)

    board.row("Incidents in the time range")
    board.add(stat("Time in incident", "sum(count_over_time((%s)%s)) * 60 or vector(0)" % (IN_INCIDENT, RANGE), unit="dtdurations", decimals=0,
                   description=incident + "This is their total length, to the minute, over all midPoints."), 6, 4)
    board.add(stat("Average length", "sum(count_over_time((%s)%s)) * 60 / (sum(count_over_time(%s%s)) > 0)"
                   % (IN_INCIDENT, RANGE, INCIDENT_STARTED, RANGE), unit="dtdurations", decimals=0, no_value="no incident",
                   description="Time in incident divided by the number of incidents: how long it takes, on average, until a midPoint "
                               "is quiet again. An incident that began before the time range adds its length and not its start."), 6, 4)
    board.add(coloured(stat("Alerts fired", [("sum(count_over_time(%s%s)) or vector(0)" % (fired("critical"), RANGE), "critical"),
                                             ("sum(count_over_time(%s%s)) or vector(0)" % (fired("warning"), RANGE), "warning")],
                            text="value_and_name", decimals=0,
                            description="How many times an alert started firing. An incident often has several: the warning that "
                                        "came first and the critical that followed."),
                       {"critical": steps(1, CRITICAL, base="text"), "warning": steps(1, WARNING, base="text")}), 6, 4)
    board.add(stat("Restarts of midPoint", "sum(resets(%s[$__range])) or vector(0)" % fleet(m("midpoint_process_uptime_seconds")), decimals=0,
                   description="How many times a midPoint started again: planned ones (an upgrade, a change of configuration) and the "
                               "other kind."), 6, 4)
    board.add(timeseries("Incidents per day", [("sum(count_over_time(%s[1d:1m] offset -1d))" % INCIDENT_STARTED, "incidents")],
                         bars=True, step="1d", decimals=0, soft_max=4, no_data="No incident in this time range.",
                         overrides=[{"matcher": {"id": "byName", "options": "incidents"},
                                     "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": SERIES}}]}],
                         description=incident + "A bar is a day in UTC and counts the incidents that started in it, on all midPoints "
                                                "together. Which midPoint had them is in the table above."), 10, 8)
    severity_of = "max by (alertname) (last_over_time(%s[$__range]) * 2 or last_over_time(%s[$__range]))" % (alerts("critical"), alerts("warning"))
    board.add(table("What fired", [
        ("Severity", severity_of, {"mappings": mapping(SEVERITIES), "width": 100}),
        ("Times", "sum by (alertname) (count_over_time(%s%s))" % (fired(), RANGE), {"width": 80}),
        ("Time firing", "sum by (alertname) (count_over_time(%s%s)) * 60" % (alerts(), RANGE), {"unit": "dtdurations", "decimals": 0, "width": 120}),
        ("midPoints", "count by (alertname) (count by (alertname, instance) (last_over_time(%s[$__range])))" % alerts(), {"width": 95}),
    ], key=[("alertname", "Alert")], sort=("Times", True), no_data="No alert fired in this time range.", compact=True,
        description="The alerts behind the incidents: how many times each started firing, for how long in total and on how many "
                    "midPoints. The one at the top is the first candidate for a fix that lasts, or for a better threshold."), 14, 8)
    board.add(timeline("Alerts over time",
                       # `offset -$__interval`: the step that follows each point and not the one before it. A point is
                       # drawn from its own time on, and the alert of the last minutes is in the last point.
                       [('label_replace(max by (alertname, instance) (max_over_time(%s[$__interval] offset -$__interval) * 2 '
                         'or max_over_time(%s[$__interval] offset -$__interval)), "alert", "$1", "alertname", "Midpoint(.*)")'
                         % (alerts("critical"), alerts("warning")), "{{alert}} · {{instance}}")],
                       SEVERITIES,
                       description="When each alert was firing; the names are without the Midpoint they all begin with. Alerts that "
                                   "fire together usually have one cause."), 24, 7)

    board.row("What the automation did")
    automation = ("From Ascender, through the automation exporter of this repository; without it the row stays empty. "
                  "It is about the whole automation, whichever midPoints are chosen above. ")
    board.add(stat("Automation", "min(automation_up)", mappings=mapping({1: ("UP", GOOD), 0: ("DOWN", CRITICAL)}), colour="background",
                   description=automation + "UP: the exporter could read its API a moment ago."), 3, 4)
    board.add(stat("Waiting for approval", "sum(automation_approvals_pending)", thresholds=steps(1, WARNING, base="text"),
                   description="Workflows that stopped before a change and wait for a person to approve or deny it. "
                               "Somebody has to open the automation and decide; an approval that waits too long expires."), 4, 4)
    board.add(stat("Waiting since", "time() - min(automation_approval_oldest_pending_timestamp_seconds)", unit="dtdurations", decimals=0,
                   no_value="nothing waits", thresholds=steps(1800, WARNING, base="text"),
                   description="How long the oldest approval has been waiting."), 4, 4)
    board.add(stat("Running now", "sum(automation_active_runs)",
                   description="Playbooks and workflows that are running or waiting for their turn. A workflow and the playbook "
                               "it runs count as two."), 3, 4)
    # zero while the exporter is there and nothing has run; nothing at all without the exporter
    none_yet = " or sum(automation_up) * 0"
    board.add(stat("Runs", [(runs('kind="playbook"') + none_yet, "playbooks"), (runs('kind="workflow"') + none_yet, "workflows")],
                   text="value_and_name", decimals=0,
                   description="Runs that ended in the time range, however they ended. A workflow that plans, waits for an approval "
                               "and then acts is one workflow and two playbooks. Runs from before the exporter started are not counted."), 6, 4)
    board.add(stat("Failed", runs(RUN_FAILED) + none_yet, thresholds=steps(1, WARNING, base="text"), decimals=0,
                   description="Playbooks and workflows that ended with a failure or an error in the time range. A denied approval "
                               "fails its workflow, and a failed playbook fails the workflow it ran in: one cause can be two here."), 4, 4)
    board.add(table("Playbooks and workflows", [
        ("Runs", runs(by="kind, template"), {"width": 70}),
        ("Failed", runs(RUN_FAILED, by="kind, template"), {"thresholds": steps(1, WARNING, base="text"), "width": 75}),
        ("Canceled", runs('status="canceled"', by="kind, template"), {"width": 85}),
        ("Last run", "max by (kind, template) (automation_template_last_run_timestamp_seconds) * 1000", {"unit": "dateTimeFromNow", "width": 130}),
        ("Last result", "max by (kind, template) (automation_template_last_run_failed)",
         {"mappings": mapping({0: ("ok", "text"), 1: ("failed", CRITICAL)}), "width": 95}),
    ], key=[("template", "Name"), ("kind", "Kind", 95)], sort=("Runs", True), compact=True, no_data="No automation reports here.",
        description=automation + "Runs, failed and canceled are counted over the time range; the last run is the last one ever. "
                                 "The playbook that runs most is the one to make faster or to let run by itself; "
                                 "the one that never runs is a runbook nobody has needed, or one nobody trusts."), 14, 11)
    board.add(timeseries("Runs per day", [(runs(by="status", stretch="[1d:1m] offset -1d"), "{{status}}")],
                         bars=True, stack=True, step="1d", decimals=0, soft_max=4, no_data="No run in this time range.",
                         overrides=[{"matcher": {"id": "byName", "options": name},
                                     "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]}
                                    for name, colour in [("successful", GOOD), ("failed", CRITICAL), ("error", SERIOUS), ("canceled", NEUTRAL)]],
                         description="Playbooks and workflows that ended in each day (UTC), by how they ended."), 10, 11)

    # Written by the backup scripts of midpoint-ansible; a midPoint whose server does not report its backups is not in these.
    board.row("Can we recover")
    board.add(stat("With backups", "count(count by (instance) (%s))" % fleet(m("midpoint_backup_last_success_timestamp_seconds", HOST)),
                   no_value="0", description="midPoints whose server reports its backups. Compare with the number of midPoints above: "
                                             "the others are backed up some other way, or not at all."), 4, 4)
    board.add(stat("Backup age", "max(%s)" % fleet(backup_age), unit="dtdurations", decimals=0,
                   thresholds=steps(26 * 3600, WARNING, 50 * 3600, CRITICAL),
                   description="Age of the newest backup on the server where it is oldest, database and keystore alike. "
                               "One is made every night; the alert comes at 26 hours."), 4, 4)
    board.add(stat("Log shipped", "max(time() - (%s > 0))" % fleet(m("midpoint_backup_wal_archived_timestamp_seconds", HOST)),
                   unit="dtdurations", decimals=0, thresholds=steps(1800, WARNING, 7200, CRITICAL),
                   description="How long ago the write-ahead log last reached the repository, on the server where that is longest ago: "
                               "what a restore right now would lose."), 4, 4)
    tested = fleet(m("midpoint_backup_restore_test_success", HOST))
    board.add(stat("Failed tests", "count(%s == 0) or count(%s) * 0" % (tested, tested), thresholds=COUNT_OF_PROBLEMS,
                   description="Servers whose last restore test did not pass. A backup that was never restored is a hope, not a backup."), 4, 4)
    board.add(stat("Restore takes", "max(%s)" % fleet(m("midpoint_backup_restore_test_restore_seconds", HOST)), unit="dtdurations", decimals=0,
                   description="At the last restore tests: the longest it took to fetch a backup and replay the log until PostgreSQL "
                               "opened. The measured part of the recovery time."), 4, 4)
    board.add(stat("Restore loses", "max(%s)" % fleet(m("midpoint_backup_restore_test_data_age_seconds", HOST)), unit="dtdurations",
                   decimals=0, thresholds=steps(1800, WARNING),
                   description="At the last restore tests: how much older than the start of the test the newest change in the "
                               "restored database was, at worst. The measured recovery point."), 4, 4)

    board.row("Are we running out of room")
    board.add(meters("Fullest file systems", [("topk(8, %s)" % fleet(HOST_USED), "{{instance}} {{mountpoint}}")],
                     thresholds=steps(*DISK_LEVELS), name_size=13,
                     description="File systems of the servers under the midPoints, the eight fullest. Warning at 80 %, critical at 90 %: "
                                 "the levels of the alerts and of the disk space runbook."), 12, 7)
    board.add(meters("Fullest pool of each midPoint", [("max by (instance) (%s)" % fleet(ANY_POOL), "{{instance}}")], name_size=13,
                     description="For every midPoint the highest of: Tomcat threads busy, Tomcat connections, JVM heap, CPU of the JVM, "
                                 "open files, disk. Which one it is shows on Golden signals of that midPoint."), 12, 7)

    board.row("Does the monitoring work")
    wide = 5 if LINKED else 6
    board.add(stat("Stalest data", "max(time() - %s)" % fleet(m("midpoint_exporter_collector_last_success_timestamp_seconds", 'collector="probe"')),
                   unit="dtdurations", decimals=0, thresholds=steps(300, WARNING, 900, CRITICAL),
                   description="Time since an exporter last completed a round, for the midPoint where that is longest ago. Everything "
                               "above is at least this old."), wide, 4)
    board.add(stat("Failing collectors", how_many(fleet(COLLECTOR_FAILING)), thresholds=COUNT_OF_PROBLEMS,
                   description="Parts of a midPoint an exporter could not read. Above zero, something on this page is missing or stale."), wide, 4)
    if LINKED:
        arrived = "sum by (instance) (count_over_time({%s}[%%s]))" % FLEET_LOGS
        board.add(from_logs(stat("Logs gone silent", "count(%s unless %s) or vector(0)" % (arrived % "1d", arrived % "1h"),
                                 thresholds=steps(1, WARNING), decimals=0,
                                 description="midPoints whose logs arrived within the last day and not within the last hour: "
                                             "their collector stopped, or cannot get through. A midPoint that never sent logs "
                                             "is not counted.")), 4, 4)
    board.add(stat("Notifications sent", "sum(increase(alertmanager_notifications_total[$__range]))", decimals=0,
                   description="Notifications Alertmanager sent in the time range, about anything and not only about midPoint. "
                               "No value: Alertmanager is not scraped into this Prometheus."), wide, 4)
    board.add(stat("Notifications failed", "sum(increase(alertmanager_notifications_failed_total[$__range]))", decimals=0,
                   thresholds=COUNT_OF_PROBLEMS,
                   description="Notifications Alertmanager could not deliver in the time range. An alert nobody receives is worse than "
                               "no alert: this page says ALL CLEAR and the mailbox stays empty."), wide, 4)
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
        links=[(name, "/d/%s?var-instance=${__value.raw}&var-datasource=${datasource}&${__url_time_range}" % uid) for name, uid in dashboards]
        + ([("Logs", logs_url("${__value.raw}"))] if LINKED else []),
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


# ------------------------------------------------------------------------------------------------
# logs
# ------------------------------------------------------------------------------------------------
# What the collectors put on every record: the instance (and env, country) of the metrics, a source
# (midpoint, postgresql, nginx, journal, kubernetes) and, where the record states one, a level in the
# same words whatever the source. See "Logs" in the README.
LOG_STREAMS = '{%s, source=~"$source", level=~"$level"}' % ONE_LOGS
LOG_LINES = LOG_STREAMS + " |= `$search`"
LOG_LEVELS = [("FATAL", CRITICAL), ("ERROR", SERIOUS), ("WARN", WARNING), ("INFO", SERIES), ("DEBUG", "#b877d9"),
              ("TRACE", "#8ab8ff"), ("none", NEUTRAL)]


def counted(streams, over="$__range", by=""):
    """LogQL: how many records of these streams hold the searched text."""
    return "sum%s(count_over_time(%s |= `$search` [%s]))" % (" by (%s) " % by if by else "", streams, over)


def logs():
    board = Board("midpoint-logs", "midPoint / Logs",
                  "The logs of one midPoint and of the server under it, from Loki: how much went wrong in the time range, "
                  "when, who complains most, and the records themselves. Filter by source, level and text; "
                  "a click on a record shows its labels.", logs=True)
    wrong = '{%s, source=~"$source", level=~"ERROR|FATAL"}' % ONE_LOGS
    warned = '{%s, source=~"$source", level="WARN"}' % ONE_LOGS
    board.add(from_logs(stat("Errors", counted(wrong), no_value="0", thresholds=steps(1, SERIOUS, base="text"),
                             description="Records with the level ERROR or FATAL in the time range, from the chosen sources "
                                         "and with the searched text. The level filter does not apply to this tile.")), 5, 4)
    board.add(from_logs(stat("Warnings", counted(warned), no_value="0", thresholds=steps(1, WARNING, base="text"),
                             description="Records with the level WARN in the time range, from the chosen sources and with the searched text.")), 5, 4)
    board.add(from_logs(stat("Records", counted(LOG_STREAMS), no_value="0",
                             description="Everything the filters let through, in the time range.")), 5, 4)
    board.add(from_logs(stat("In the last hour", 'sum(count_over_time({%s}[1h]))' % ONE_LOGS, no_value="none",
                             thresholds=steps(1, "text", base=WARNING),
                             description="Records of this midPoint that arrived in the last hour, whatever the filters. "
                                         "None while midPoint is up means that its collector does not deliver: the other panels "
                                         "then show the past, not the present.")), 4, 4)
    board.add(from_logs(stat("Sources", 'count(sum by (source) (count_over_time({%s}[$__range])))' % ONE_LOGS, no_value="0",
                             description="How many sources sent records in the time range: the log of midPoint alone, or also "
                                         "the database, the proxy and the journal of the server.")), 5, 4)

    board.row("When")
    by_level = 'label_replace(%s, "level", "none", "level", "^$")' % counted(LOG_STREAMS, "$__auto", "level")
    board.add(from_logs(timeseries("Records by level", [(by_level, "{{level}}")], bars=True, stack=True, decimals=0,
                                   no_data="No record in this time range.",
                                   overrides=[{"matcher": {"id": "byName", "options": name},
                                               "properties": [{"id": "color", "value": {"mode": "fixed", "fixedColor": colour}}]}
                                              for name, colour in LOG_LEVELS],
                                   description="A bar per step of time. 'none' are records that state no level, "
                                               "such as the requests in the access log of the proxy.")), 12, 8)
    board.add(from_logs(timeseries("Records by source", [(counted(LOG_STREAMS, "$__auto", "source"), "{{source}}")],
                                   bars=True, stack=True, decimals=0, by_name=True, no_data="No record in this time range.",
                                   description="midpoint: its own log. postgresql, nginx, journal: the server it runs on. "
                                               "kubernetes: other containers of its pod.")), 12, 8)

    board.row("Who complains")
    loudest = ('topk(10, sum by (logger) (count_over_time({%s, source="midpoint", level=~"WARN|ERROR"} |= `$search` '
               '| regexp `\\((?:[^.()\\s]+\\.)*(?P<logger>[^.()\\s]+)\\): ` [$__range])))' % ONE_LOGS)
    # A table and not bars on a scale: with one class in the list a bar chart would be one block without a name.
    count = {"custom.cellOptions": {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"},
             "color": {"mode": "fixed", "fixedColor": SERIES}, "min": 0, "decimals": 0}
    board.add(from_logs(table("midPoint: classes with most warnings and errors", [("Records", loudest, count)],
                              key=[("logger", "Class", 330)], sort=("Records", True),
                              no_data="No warning or error of midPoint in this time range.",
                              description="The ten classes of midPoint that wrote most WARN and ERROR records in the time range, "
                                          "by the last part of the logger name. The one on top is where to start reading.")), 12, 9)
    units = ('topk(10, sum by (unit) (count_over_time({%s, source="journal", level=~"WARN|ERROR|FATAL"} |= `$search` [$__range])))' % ONE_LOGS)
    board.add(from_logs(table("Server: units with most warnings and errors", [("Records", units, count)],
                              key=[("unit", "Unit", 330)], sort=("Records", True),
                              no_data="No warning or error in the journal in this time range, or no journal at all.",
                              description="The ten systemd units of the server that logged most at the priorities warning, "
                                          "err and above in the time range. Empty for a midPoint that sends no journal, "
                                          "such as one in Kubernetes.")), 12, 9)

    board.row("Records")
    # The level once more, next to the records: by the time one reads them the filter in the top bar is a
    # screen away, and INFO, of which there is most, is what one wants out of the way first. The links set
    # that same filter and keep everything else that is chosen, the time range included.
    kept = ["datasource", "logs"] + [label for label, _ in GROUPS] + ["instance", "source", "search", LOG_FILTERS]

    def showing(*levels):
        chosen = ["${%s:queryparam}" % name for name in kept] + ["var-level=" + level for level in levels or ["%24__all"]]
        return "</d/midpoint-logs?" + "&".join(chosen) + "&${__url_time_range}>"
    board.add(text("Show **[errors](%s)** \u00b7 **[warnings and errors](%s)** \u00b7 **[everything](%s)** "
                   "\u2003 now: ${level:text}. The same filter as *Level* in the top bar."
                   % (showing("ERROR", "FATAL"), showing("WARN", "ERROR", "FATAL"), showing())), 24, 2)
    board.add(records("Newest first", LOG_LINES,
                      description="At most 1000 records; narrow the time range or the filters to see further back. "
                                  "A stack trace is one record."), 24, 18)
    return board


BOARDS = [home, all_instances, golden_signals, identity_governance, tasks, jvm, server, exporter, logs]


WITHOUT_LOGS = "without-logs"


def render(linked=True):
    """linked: False gives the set for a Grafana without Loki: no dashboard of logs, and nothing that asks for them."""
    global LINKED
    LINKED, files = linked, {}
    for build in BOARDS:
        if build is logs and not linked:
            continue
        board = build()
        files[board.uid + ".json"] = json.dumps(board.json(), indent=2, ensure_ascii=False) + "\n"
    LINKED = True
    return files


def main():
    sets = {"": render(), WITHOUT_LOGS: render(linked=False)}
    targets_ = [(top / sub, files) for top in (OUT, CHART / "dashboards") for sub, files in sets.items()]
    if "--check" in sys.argv:
        stale = [str(folder / name) for folder, files in targets_ for name, content in files.items()
                 if not (folder / name).exists() or (folder / name).read_text(encoding="utf-8") != content]
        stale += [str(path) for folder, files in targets_ for path in folder.glob("*.json") if path.name not in files]
        stale += [str(copy) for source, copy in COPIES
                  if not copy.exists() or copy.read_text(encoding="utf-8") != source.read_text(encoding="utf-8")]
        if stale:
            sys.exit("out of date, run generate.py: " + ", ".join(stale))
        print("up to date: %d dashboards, and %d for a Grafana without Loki" % (len(sets[""]), len(sets[WITHOUT_LOGS])))
        return
    for folder, files in targets_:
        folder.mkdir(parents=True, exist_ok=True)
        for path in folder.glob("*.json"):
            path.unlink()
        for name, content in files.items():
            (folder / name).write_text(content, encoding="utf-8")
    for source, copy in COPIES:
        copy.parent.mkdir(exist_ok=True)
        shutil.copyfile(source, copy)
    for name, content in sets[""].items():
        without = sets[WITHOUT_LOGS].get(name)
        print("%-40s %3d panels%s" % (name, content.count('"gridPos"'),
                                      "" if without is None else ", %d without the logs" % without.count('"gridPos"')))


if __name__ == "__main__":
    main()
