#!/usr/bin/env python3
"""Checks the generated dashboards.

    python3 tools/check.py
        structure only: valid JSON, unique ids, panels inside the grid and not overlapping,
        every panel has a query, every query selects the chosen midPoint (or, on the dashboard
        of all instances, the midPoints the filters let through); and that the set for a
        Grafana without Loki asks no Loki and links to no dashboard of logs

    python3 tools/check.py --prometheus http://localhost:9090 [--instance HOST]
        also sends every query to a Prometheus that holds metrics of midpoint-exporter and
        reports the queries Prometheus refuses and those that return nothing

    python3 tools/check.py --loki http://localhost:3100 --instance HOST
        the same for the queries in LogQL (the dashboard of logs, and what the other dashboards
        ask about the logs), sent to a Loki that holds logs of that midPoint

Queries are those of the panels and those of the marks drawn across the graphs (annotations).

Exit code 1 when a structural check fails or a query is refused. A query that returns
nothing is reported but is not a failure: an instance without open work items has no oldest one.
"""
import argparse
import json
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import generate  # noqa: E402  the selectors and the group labels are defined there

# Series that are not about a midPoint and so cannot select one: the home page asks Alertmanager
# whether its notifications get through, and the automation what it ran.
NOT_A_MIDPOINT = ("alertmanager_", "automation_")


def problems_of(path, board):
    found, seen, placed = [], set(), []
    for made in board["panels"]:
        where = "%s: panel %r" % (path.name, made.get("title") or made["type"])
        if made["id"] in seen:
            found.append(where + ": duplicate id")
        seen.add(made["id"])
        grid = made["gridPos"]
        if grid["x"] < 0 or grid["x"] + grid["w"] > 24:
            found.append(where + ": outside the 24 columns")
        for other_where, other in placed:
            if (grid["x"] < other["x"] + other["w"] and other["x"] < grid["x"] + grid["w"]
                    and grid["y"] < other["y"] + other["h"] and other["y"] < grid["y"] + grid["h"]):
                found.append("%s overlaps %s" % (where, other_where))
        placed.append((where, grid))
        if made["type"] in ("row", "text"):
            continue
        if not made.get("targets"):
            found.append(where + ": no query")
        for query in made.get("targets", []):
            if (not any(one in query["expr"] for one in (generate.SEL, generate.FLEET, generate.ONE_LOGS))
                    and not any(name in query["expr"] for name in NOT_A_MIDPOINT)):
                found.append(where + ": a query does not select the chosen midPoint")
            if query["datasource"]["uid"] != {"prometheus": "${datasource}", "loki": "${logs}"}[query["datasource"]["type"]]:
                found.append(where + ": a query does not use the data source variable")
    for mark in board["annotations"]["list"]:
        if "expr" not in mark:
            continue
        where = "%s: mark %r" % (path.name, mark["name"])
        if generate.SEL not in mark["expr"]:
            found.append(where + ": does not select the chosen midPoint")
        if mark["datasource"]["uid"] != {"prometheus": "${datasource}", "loki": "${logs}"}[mark["datasource"]["type"]]:
            found.append(where + ": does not use the data source variable")
    names = [variable["name"] for variable in board["templating"]["list"]]
    if '"loki"' in json.dumps(board) and "logs" not in names:
        found.append("%s: asks Loki and has no variable for its data source" % path.name)
    # A dashboard is about one midPoint or about several, and the two kinds name their variable differently:
    # the links between the dashboards carry the variables by name, and several midPoints handed to a
    # dashboard about one leave it empty. The same for the free filters of the metrics and of the logs.
    several = generate.MANY in names
    asks_logs_only = path.name == "midpoint-logs.json"
    wanted = ["datasource", generate.MANY if several else "instance",
              generate.LOG_FILTERS if asks_logs_only else "filters"] + [label for label, _ in generate.GROUPS]
    for name in wanted:
        if name not in names:
            found.append("%s: no variable %r" % (path.name, name))
    for name in ["instance", generate.MANY, "filters", generate.LOG_FILTERS]:
        if name in names and name not in wanted:
            found.append("%s: variable %r belongs to the other kind of dashboard" % (path.name, name))
    for variable in board["templating"]["list"]:
        if variable["name"] == "instance" and (variable["multi"] or variable["includeAll"]):
            found.append("%s: 'instance' takes several midPoints; that is what %r is for" % (path.name, generate.MANY))
    return found


def resolve(expr, instance):
    """What Grafana would send: the filters on "All", the chosen midPoint by name, a time range of a week."""
    expr = expr.replace('instance=~"$%s"' % generate.MANY, 'instance=~".*"')
    for label, _ in generate.GROUPS:
        expr = expr.replace('%s=~"$%s"' % (label, label), '%s=~".*"' % label)
    return expr.replace("$instance", instance).replace("$__range", "7d").replace("$__interval", "5m")


def ask(prometheus, expr):
    url = prometheus.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    try:
        with urllib.request.urlopen(url, timeout=30) as answer:
            body = json.load(answer)
    except urllib.error.HTTPError as error:
        try:
            return None, json.load(error).get("error", str(error))
        except ValueError:
            return None, str(error)
    return len(body["data"]["result"]), None


def resolve_logs(expr, instance):
    """What Grafana would send to Loki: every source and level, no text searched, a time range of a day."""
    expr = expr.replace('instance=~"$%s"' % generate.MANY, 'instance=~".*"')
    for label, _ in generate.GROUPS:
        expr = expr.replace('%s=~"$%s"' % (label, label), '%s=~".*"' % label)
    for name, value in [("$source", ".*"), ("$level", ".*"), ("$search", ""),
                        ("${instance:pipe}", instance), ("$instance", instance),
                        ("$__range", "1d"), ("$__auto", "5m")]:
        expr = expr.replace(name, value)
    return expr


def ask_logs(loki, expr, records):
    """records: the query returns log records and not numbers, and Loki wants a range for those."""
    if records:
        url = loki.rstrip("/") + "/loki/api/v1/query_range?" + urllib.parse.urlencode({"query": expr, "since": "1d", "limit": 1})
    else:
        url = loki.rstrip("/") + "/loki/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    try:
        with urllib.request.urlopen(url, timeout=60) as answer:
            body = json.load(answer)
    except urllib.error.HTTPError as error:
        return None, error.read().decode("utf-8", "replace").strip() or str(error)
    return len(body["data"]["result"]), None


def of(boards, kind):
    """Every query for one kind of data source: (board, panel, query). A mark counts as a panel of records."""
    asked = [(board, made, query) for board in boards.values() for made in board["panels"]
             for query in made.get("targets", []) if query["datasource"]["type"] == kind]
    for board in boards.values():
        for mark in board["annotations"]["list"]:
            if "expr" in mark and mark["datasource"]["type"] == kind:
                asked.append((board, {"title": "mark: " + mark["name"], "type": "logs"}, {"expr": mark["expr"], "refId": "-"}))
    return asked


def load(folder):
    return {path: json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prometheus", help="base URL of a Prometheus with metrics of midpoint-exporter")
    parser.add_argument("--loki", help="base URL of a Loki with logs of the midPoint named by --instance")
    parser.add_argument("--instance", help="the midPoint to send the queries for; default: the first one that has midpoint_up")
    arguments = parser.parse_args()

    boards = load(ROOT / "dashboards")
    without = load(ROOT / "dashboards" / generate.WITHOUT_LOGS)
    failed = []
    for path, board in without.items():
        failed += problems_of(path, board)
        if "loki" in path.read_text(encoding="utf-8") or "midpoint-logs" in path.read_text(encoding="utf-8"):
            failed.append("%s/%s: asks Loki or links to the logs" % (generate.WITHOUT_LOGS, path.name))
    if sorted(path.name for path in without) != sorted(path.name for path in boards if path.name != "midpoint-logs.json"):
        failed.append("the set without the logs is not the other dashboards")
    uids = [board["uid"] for board in boards.values()]
    if len(set(uids)) != len(uids):
        failed.append("two dashboards share a uid")
    for path, board in boards.items():
        failed += problems_of(path, board)
        if path.stem != board["uid"]:
            failed.append("%s: the file name is not the uid" % path.name)
    panels = sum(1 for board in boards.values() for made in board["panels"] if made["type"] not in ("row", "text"))
    queries = sum(len(made.get("targets", [])) for board in boards.values() for made in board["panels"])
    marks = sum(1 for board in boards.values() for mark in board["annotations"]["list"] if "expr" in mark)
    print("%d dashboards, %d panels, %d queries, %d marks; without the logs %d dashboards; structure: %s"
          % (len(boards), panels, queries, marks, len(without), "FAILED" if failed else "ok"))

    if arguments.prometheus:
        instance = arguments.instance
        if not instance:
            url = arguments.prometheus.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": "midpoint_up"})
            with urllib.request.urlopen(url, timeout=30) as answer:
                series = [result["metric"] for result in json.load(answer)["data"]["result"]]
            if not series:
                sys.exit("this Prometheus has no midpoint_up: nothing to check the queries against")
            instance = series[0]["instance"]
        print("queries sent for instance=%s, filters on All" % instance)
        refused = empty = 0
        asked = of(boards, "prometheus")
        for board, made, query in asked:
            count, error = ask(arguments.prometheus, resolve(query["expr"], instance))
            if error:
                refused += 1
                failed.append("%s: panel %r: Prometheus refused query %s: %s" % (board["uid"], made["title"], query["refId"], error))
            elif count == 0:
                empty += 1
                print("  nothing returned: %s / %s (%s)" % (board["title"], made["title"], query["refId"]))
        print("%d queries sent, %d refused, %d returned nothing" % (len(asked), refused, empty))

    if arguments.loki:
        if not arguments.instance:
            sys.exit("--loki needs --instance: the midPoint whose logs that Loki holds")
        print("queries sent to Loki for instance=%s, every source and level, no text" % arguments.instance)
        refused = empty = 0
        asked = of(boards, "loki")
        for board, made, query in asked:
            count, error = ask_logs(arguments.loki, resolve_logs(query["expr"], arguments.instance), made["type"] == "logs")
            if error:
                refused += 1
                failed.append("%s: panel %r: Loki refused query %s: %s" % (board["uid"], made["title"], query["refId"], error))
            elif count == 0:
                empty += 1
                print("  nothing returned: %s / %s (%s)" % (board["title"], made["title"], query["refId"]))
        print("%d queries sent, %d refused, %d returned nothing" % (len(asked), refused, empty))

    for line in failed:
        print("FAILED " + line)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
