# midpoint-grafana-dashboards

Grafana dashboards and Prometheus alert rules for [midPoint](https://evolveum.com/midpoint/), the
open source identity governance and administration platform by Evolveum. They read the metrics of
[midpoint-exporter](https://github.com/lukas-pastva/midpoint-exporter), scraped or pushed; one
dashboard reads the logs of the midPoints from [Loki](https://grafana.com/oss/loki/), and the
others show where the log holds an error and lead to the records.

| Dashboard | Answers |
|---|---|
| **midPoint / Home** | The page to keep open. Is anything wrong right now and what exactly, how many incidents were there and how long did they take, how available were the midPoints, can we recover, are we running out of room, does the monitoring itself work? With your own links to the midPoints, the automation and the runbooks. See [The home page](#the-home-page). |
| **midPoint / All instances** | Which of our midPoints are up, which need attention, and how do they compare? One row per midPoint, then one line per midPoint in every chart. Click a midPoint to open the dashboards below for it. |
| **midPoint / Golden signals** | Is midPoint serving its users, and how close is it to its limits? Latency, traffic, errors and saturation on one page. Start here. |
| **midPoint / Identity governance** | What does midPoint manage? Users by status, resources and their availability, accounts by synchronization situation, accounts without an owner, open approvals and how long the oldest one waits, certification campaigns. |
| **midPoint / Tasks** | Did reconciliation, import and live synchronization run, how did they end, how long did they take, which one is late? |
| **midPoint / JVM and Tomcat** | Memory and garbage collection, CPU, threads, open files, disk, Tomcat's thread pool, connections and sessions. |
| **midPoint / Server** | For a midPoint on a server of its own: how full are the file systems of the midPoint home and of the database, and how fast do they fill? CPU, memory, disks and network of the machine, from node_exporter. And the backups: how old is the newest one, does the write-ahead log keep arriving, did the last restore test pass. |
| **midPoint / Exporter** | Is the monitoring itself healthy? Collectors, what the monitoring costs midPoint, whether midPoint accepts the exporter's login, the push queue. |
| **midPoint / Logs** | What went wrong, when, and who complains most? The logs of one midPoint and of the server under it, from Loki: errors and warnings in the time range, records over time by level and by source, the classes of midPoint and the units of the server that log most warnings and errors, and the records themselves, filtered by source, level and text. |

The first two are about all midPoints, the other seven about one. Every dashboard has the same
filters and links to the others that keep the selection: the environment and the country
everywhere, the chosen midPoint between the dashboards about one. From *Home* or *All instances*
a dashboard about one midPoint opens on the first of its list, or, by a click on a row of their
tables, on the midPoint of that row.

## The home page

*midPoint / Home* is for the screen on the wall and for the first tab of whoever is on duty. It
reads top to bottom, most urgent first:

| Part | What it shows |
|---|---|
| First row | **State**: ALL CLEAR, WARNING or CRITICAL, by the worst alert firing or a midPoint that is down or silent. Alerts firing by severity, midPoints up, down and silent, incidents and availability in the time range, when the last incident was |
| Firing now | The warning and critical alerts that fire: which midPoint, which alert, about what (the resource, task, node, file system, collector or part of the backup) and since when |
| midPoints | One row per midPoint, those with alerts first: status, alerts, availability, incidents, restarts, version, uptime, the fullest disk, the age of the newest backup, the last restore test. A click opens the other dashboards for that midPoint |
| Incidents in the time range | Time in incident, average length, alerts fired by severity, restarts; incidents per day; which alerts fired how many times and for how long; when each was firing |
| What the automation did | For Ascender next to the midPoints: approvals that wait for a person and since when, what runs now, runs of playbooks and workflows in the time range and how many failed, per day and per playbook with its last run. See [The automation exporter](#the-automation-exporter) |
| Can we recover | midPoints with backups, the oldest newest backup, the write-ahead log, failed restore tests, and what the last restore tests measured: how long the database took to come back and how much a restore would lose |
| Are we running out of room | The fullest file systems of the servers and the fullest pool of each midPoint |
| Does the monitoring work | The stalest data, failing collectors, notifications Alertmanager sent and those it could not deliver |

How it counts:

- **The time range is the period.** Everything that counts something counts over the time range
  chosen top right (the last seven days when the page opens); the first row and *Firing now* show
  the state at its end. Choose last month and the page is a monthly report.
- **An incident** is a stretch of time in which a midPoint had at least one warning or critical
  alert firing. Alerts that overlap on one midPoint make one incident: the warning about a disk at
  80 % and the critical at 90 % are one incident with two alerts. Info alerts do not count.
- **The alerts are read from Prometheus**, from the series `ALERTS` and `ALERTS_FOR_STATE` it keeps
  for its own rules. So the page needs the alert rules of this repository in the Prometheus it
  reads; without them *State* still turns red for a midPoint that is down, and the incident panels
  stay empty. It counts alerts whose names begin with `Midpoint`. Silences and inhibitions of
  Alertmanager are not seen here: a silenced alert still fires.
- **Availability** is the share of minutes in which the health endpoint answered. A minute without
  metrics counts as down: a midPoint nobody can see is not known to work. A midPoint that appeared
  during the time range is measured from then on.
- **Notifications** come from Alertmanager's own metrics, if it is scraped into the same
  Prometheus, and are about all its alerts, not only those about midPoint.
- **Runs of the automation** come from the automation exporter below and are about the whole
  automation, whichever midPoints are chosen. A workflow that plans, waits for an approval and
  then acts is one workflow and two playbooks; a denied approval fails its workflow.

Your own links go to the top of the page, in front of the menu of dashboards: with the chart
through `home.links` (below), by hand in the settings of the dashboard. To make the page the first
thing Grafana shows, set `home_page = /d/midpoint-home` in the section `[users]` of `grafana.ini`
(with the Grafana chart: `grafana.ini.users.home_page`). On a wall screen, add `?kiosk` to the
address.

### The automation exporter

Ascender has metrics of its own at `/api/v2/metrics`. They count everything that has a
status together: on the installation this was built on, "37 successful" was 14 playbooks, 2
workflows, 2 approvals and 19 updates of the project from git, and no template has a name there.
So the row *What the automation did* reads a small exporter instead,
[`exporters/automation_exporter.py`](exporters/automation_exporter.py): one Python script,
standard library only, that asks the API what the row needs.

| Series | Meaning |
|---|---|
| `automation_runs{kind, template, status}` | Runs of a playbook (`kind="playbook"`) or a workflow that ended `successful`, `failed`, `error` or `canceled`, as the database holds them. Every template has all four from the start, at zero |
| `automation_template_last_run_timestamp_seconds`, `automation_template_last_run_failed` | When the last run of a template ended, and whether it failed |
| `automation_active_runs{kind}` | Running or waiting for their turn |
| `automation_approvals_pending`, `automation_approval_oldest_pending_timestamp_seconds` | Approvals a person has to give, and since when the oldest waits |
| `automation_up`, `automation_info{version}`, `automation_last_reading_timestamp_seconds`, `automation_reading_duration_seconds` | The exporter's own state |

- **It reads and never writes.** Give it the token of a user who is a *system auditor*, created
  with the scope *read*: such a token can see every template, job and approval and can start or
  change nothing.
- **The counts are those of the database**, so they survive a restart of the exporter, and they
  drop when old jobs are cleaned up. The dashboard adds up their growth minute by minute and
  leaves the drops out; `increase()` would take a drop for a reset and count the rest again.
- **It is cheap on the API**: six requests a reading, plus four per template that has run since
  the last one. While the API does not answer, it keeps serving the last counts with
  `automation_up 0`, so the runs made meanwhile are counted once it is back.

```bash
AUTOMATION_URL=https://ascender.example.com AUTOMATION_TOKEN=... python3 exporters/automation_exporter.py
curl -s localhost:9741/metrics
```

With the chart: `automation.enabled`, `automation.url` and `automation.existingSecret` (below).
Without it the row stays empty and nothing else changes. Where network policies guard the
automation, its web pods have to accept connections from the exporter's pod (label
`app.kubernetes.io/component: automation-exporter`).

## Several midPoints

One Prometheus can hold the metrics of many midPoints, some scraped, some pushing from behind a
firewall. The dashboards tell them apart by labels and by nothing else:

| Label | Meaning | Filter |
|---|---|---|
| `instance` | the name of a midPoint | **midPoint**: one, on the dashboards about a single instance. **midPoints**: any number, on *Home* and *All instances* |
| `env` | environment: `prod`, `test`, ... | **Environment**, several values or all |
| `country` | where the midPoint runs or whom it serves | **Country**, several values or all |
| any other | a customer, a team, a data centre, ... | **Filters**: pick a label and a value, and Grafana adds it to every query of the dashboard |

A midPoint without `env` or `country` is still shown while the filter says *All*. `job` is not
used, so pulled and pushed midPoints sit side by side whatever their job is called. If one
midPoint reaches Prometheus under two jobs, its numbers double: narrow it with **Filters**.

In a link the one midPoint is `var-instance=`, the several are `var-midpoints=`. The two kinds of
dashboard name their variable differently on purpose: the links between the dashboards carry
every variable along by its name, and *All* handed to a dashboard about one midPoint leaves it
empty. Until 0.8.3 both were `instance`, and that is what the links at the top of *Home* and
*All instances* did. For the same reason **Filters** on *Logs* are a variable of their own
(`log_filters`): a label of the metrics is not a label of the logs.

The labels are set where the exporter is configured. With the
[chart of midpoint-exporter](https://github.com/lukas-pastva/midpoint-exporter#several-midpoints):

```yaml
instances:
  - name: prod-sk
    instance: midpoint.example.sk
    labels: {env: prod, country: sk}
    ...
```

Without the chart they are `REMOTE_WRITE_LABELS=instance=...,env=...,country=...` for an
exporter that pushes and static labels of the scrape job for one that is scraped.

A fleet grouped by other labels than `env` and `country`: change `GROUPS` at the top of
[`generate.py`](generate.py) and run it.

## Logs

*midPoint / Logs* asks a second data source, Loki, picked through the variable **Logs**. Its list
of midPoints comes from Loki too: it offers those whose logs Loki holds, so the dashboard opens
on a midPoint that has something to show and not on one that sends no logs. The link from any
other dashboard still opens the logs of the midPoint you were looking at; for one that sends
none it says that there are none. It expects these labels on the records:

| Label | Meaning |
|---|---|
| `instance` | the name of the midPoint, the same as on its metrics (`env` and `country` are welcome too) |
| `source` | where the record comes from: `midpoint` for midPoint's own log, and whatever you call the rest (`postgresql`, `nginx`, `journal`, `kubernetes`) |
| `level` | `DEBUG`, `INFO`, `WARN`, `ERROR` or `FATAL`, in these words whatever the source calls them, on the records that state a level |
| `unit` | on records of a journal, the systemd unit. Only the panel of units needs it |

For a midPoint on a server of its own,
[midpoint-ansible](https://github.com/lukas-pastva/midpoint-ansible#logs) installs a collector
(Grafana Alloy) that sends the log of midPoint, of PostgreSQL and of nginx and the journal with
exactly these labels. For a midPoint in Kubernetes any collector of pod logs will do; with Alloy,
this is the part about midPoint:

```alloy
// in discovery.relabel: name the container of midPoint the way its metrics do
rule {
  source_labels = ["__meta_kubernetes_namespace", "__meta_kubernetes_pod_container_name"]
  regex         = "midpoint;midpoint"
  target_label  = "instance"
  replacement   = "midpoint.example.com"
}
// ... and the same for source = "midpoint", env and country

// in loki.process: a record starts with a date, a stack trace belongs to it, the level is a label
stage.cri {}
stage.match {
  selector = `{source="midpoint"}`

  stage.multiline {
    firstline     = `^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2},\d{3} `
    max_wait_time = "3s"
    max_lines     = 500
  }
  stage.regex {
    expression = `^\S+ \S+ \[[^\]]*\] \[.*?\] (?P<level>TRACE|DEBUG|INFO|WARN|ERROR) `
  }
  stage.labels {
    values = { level = "" }
  }
}
```

How it reads:

- **A record is what the collector made of the lines.** With the rules above a stack trace is
  one record, counted once and shown whole.
- **The tiles *Errors* and *Warnings* ignore the level filter** (they are a level each); they do
  follow the source and the text. *In the last hour* ignores every filter: it says whether logs
  arrive at all.
- **The list of midPoints is read when the dashboard opens**, for the time range it opens with,
  and not again when the range changes: on a range from before the logs Loki would offer nobody,
  and the dashboard would lose the midPoint you chose. A midPoint whose first logs arrived since
  then is on the list after a reload of the page.
- **An address that says *All* for the midPoint** (a bookmark of a link from *Home* made before
  0.8.3) shows the logs of every midPoint that sends some, until one is chosen in the top bar.
- **Text** is searched as it is typed, case and all; it is not a regular expression.
- **Level** offers every level, whether the time range holds records of it or not: a link that
  asks for the errors then shows none where there are none, and not everything.
- **Above the records the level is one click away**: *errors* (ERROR and FATAL), *warnings and
  errors*, or *everything*. It is the filter *Level* of the top bar once more, where the records
  are read: INFO is most of any log and the first thing one wants out of the way. The source, the
  text and the time range stay as they are.
- **'none'** in *Records by level* are records that state no level, such as the requests in the
  access log of a proxy.
- **Classes** are the last part of the logger name of midPoint's default log pattern
  (`... LEVEL (logger): message`).

### The logs on the other dashboards

A graph says that something happened, the log says what. With a Loki next to Prometheus the
dashboards of metrics are tied to the logs in four ways:

| Where | What | For what |
|---|---|---|
| Every graph of the dashboards about one midPoint (*Golden signals*, *Identity governance*, *Tasks*, *JVM and Tomcat*, *Server*, *Exporter*) | A red mark where the log of that midPoint or of its server holds a record at the level ERROR or FATAL. Pointing at it shows the time, the source and the start of the record. The switch **Errors in the log** in the top bar hides the marks | The response time rose at 14:02: was there an error at 14:02, and which |
| *Home* | In the table of midPoints the column **Log errors**: ERROR and FATAL records in the time range, a click opens exactly those. In the last row the tile **Logs gone silent**: midPoints whose logs came within the last day and not within the last hour | Which midPoint to look at first, and whether the logs can be trusted to be complete |
| *Golden signals*, row *Errors* | **Warnings and errors in the log**, a bar per step of time next to the failed requests; the link in its title opens those records | Requests can fail without a line in the log, and the log can fill with errors while every request is answered |
| The names in the tables: a midPoint on *Home* (also in *Firing now*) and on *All instances*, a task on *Tasks*, a resource on *Identity governance* | A click offers the logs: of that midPoint, or the records of midPoint's log that hold the name of that task or resource (midPoint writes `Task(id:..., name:..., oid:...)` and `resource:oid(name)`) | From "this task failed" to what it wrote, without typing a query |

And the other way round, on *Logs*: the times when an alert of that midPoint was firing are
drawn across its charts, with the name of the alert (switch **Alerts**).

Worth knowing:

- The marks are the newest hundred errors of the time range. A midPoint that logs more of them
  than that shows the latest; the count on *Home* and the bars on *Golden signals* are complete.
- The dashboards carry a hidden variable `logs`, the Loki data source. With several Lokis in one
  Grafana it takes the default one; choose another on *Logs* and the links between the
  dashboards carry it along.
- *Home* counts only logs that carry the label `instance`, so whatever else shares the Loki is
  not counted as a midPoint.

Without a Loki, set `dashboards.logs: false` in the chart: it then installs the same dashboards
without *Logs* and without anything above, so that no panel asks a data source that is not
there. By hand, import the files from [`dashboards/without-logs`](dashboards/without-logs)
instead of those in `dashboards`.

## The golden signals, for midPoint

| Signal | Where it comes from | Read it knowing that |
|---|---|---|
| **Latency** | Tomcat's request timer: time spent divided by requests; the exporter's own probes of the health endpoint and of a REST call | Tomcat keeps a count and a sum, no histogram: there is an average, no percentiles. For percentiles use the metrics of the reverse proxy or ingress in front of midPoint. |
| **Traffic** | Requests per second, bytes in and out, GUI sessions | The exporter's own requests are in it, about one per second. |
| **Errors** | Share of requests Tomcat counts as failed; resources down; tasks that ended with an error; items tasks failed to process; nodes with problems | Tomcat counts every answer with status 400 and above, so wrong passwords and missing pages too. For an identity system the second half of the list matters more: midPoint can answer every request and still fail to provision. |
| **Saturation** | Tomcat threads and connections, JVM heap, CPU, open files and disk, each as a share of its limit; load per CPU; CPU spent in garbage collection | The repository's connection pool is not there: midPoint does not publish it through the actuator. |

## Installing

**Grafana, by hand.** Dashboards → New → Import, and upload the files from [`dashboards/`](dashboards).
Nothing to fill in: the dashboards pick the data source through a variable.

**Grafana, provisioned from files.** Put `dashboards/*.json` where a
[dashboard provider](https://grafana.com/docs/grafana/latest/administration/provisioning/#dashboards)
reads them.

**Kubernetes with kube-prometheus-stack.** The chart in this repository creates one ConfigMap per
dashboard, labelled for Grafana's dashboard sidecar, and a `PrometheusRule` with the alerts:

```bash
helm install midpoint-dashboards ./charts/midpoint-grafana-dashboards -n monitoring
```

| Value | Default | |
|---|---|---|
| `dashboards.label`, `dashboards.labelValue` | `grafana_dashboard`, `"1"` | What the sidecar selects ConfigMaps by |
| `dashboards.folder` | `midPoint` | Grafana folder, passed as the annotation `dashboards.folderAnnotation`. It needs `sidecar.dashboards.folderAnnotation: grafana_folder` and `sidecar.dashboards.provider.foldersFromFilesStructure: true` in the Grafana chart; without them the dashboards land in the default folder |
| `dashboards.logs` | `true` | `false` installs the dashboards without *midPoint / Logs* and without the marks, counts and links that ask Loki (see *The logs on the other dashboards*) |
| `home.links` | `[]` | Links at the top of *midPoint / Home*, a list of `title`, `url` and optionally `icon` and `tooltip`: the midPoints themselves, the automation, the runbooks. Each opens in a new tab |
| `automation.enabled` | `false` | Runs the automation exporter next to the dashboards: a Deployment of the stock `python` image with the script from a ConfigMap, a Service and a `ServiceMonitor` |
| `automation.url` | | Base URL of Ascender as the pod reaches it, for example `http://ascender-app-service.ascender.svc` |
| `automation.existingSecret`, `automation.secretKey` | , `token` | The Secret with the API token of a system auditor, and its key |
| `automation.interval` | `60` | Seconds between two readings of the API |
| `automation.serviceMonitor.enabled`, `.labels` | `true`, `{}` | Needs the Prometheus Operator; without it scrape the Service on port 9741 |
| `rules.enabled` | `true` | Needs the Prometheus Operator |
| `rules.labels` | `{}` | Labels your Prometheus selects rules by, for example `release: kube-prometheus-stack` |
| `rules.disabled` | `[]` | Alerts to leave out, by name |
| `rules.additionalLabels` | `{}` | Labels added to every alert, for routing |

**Prometheus without the operator.** [`alerts/midpoint.rules.yml`](alerts/midpoint.rules.yml) is a
plain rule file for `rule_files`.

## Alerts

`critical`: somebody should look now. `warning`: look today. `info`: worth knowing. The thresholds
are starting points; installations of midPoint differ by orders of magnitude.

| Alert | Severity | Fires when |
|---|---|---|
| `MidpointDown` | critical | the health endpoint has not answered UP for 5 minutes |
| `MidpointMetricsMissing` | warning | nothing has arrived from any exporter for 15 minutes |
| `MidpointNotReporting` | warning | one midPoint delivered metrics within the last day and nothing for 15 minutes, while others still report |
| `MidpointRestNotAnswering` | warning | midPoint is UP but a simple REST call fails |
| `MidpointNodeDown` | critical | a node is recorded as not running |
| `MidpointNodeNotCheckingIn` | warning | a node has not written its check-in time for 10 minutes |
| `MidpointNodeError` | warning | the task manager of a node reports an error state |
| `MidpointSchedulerStopped` | warning | a node is up but its task scheduler is stopped |
| `MidpointResourceDown` | warning | a resource is not up and not in maintenance |
| `MidpointTaskFailed` | warning | the last run of a task ended with a fatal error |
| `MidpointTaskPartialError` | info | the last run of a task failed on some objects |
| `MidpointTaskOverdue` | warning | a task with an interval is ready to run and has not finished a run for three intervals |
| `MidpointWorkItemWaitingLong` | info | the oldest open work item has waited more than a week |
| `MidpointRequestsFailing` | warning | more than 5 % of requests fail, with real traffic |
| `MidpointSlow` | warning | the average request takes more than 3 seconds, with real traffic |
| `MidpointRequestThreadsExhausted` | warning | Tomcat's request threads are more than 90 % busy |
| `MidpointHeapExhausted` | critical | the long-lived heap is more than 90 % full after garbage collection |
| `MidpointGarbageCollectionHeavy` | warning | more than a quarter of CPU time goes to garbage collection |
| `MidpointOpenFilesNearLimit` | warning | more than 80 % of the open file limit is used |
| `MidpointDiskAlmostFull`, `MidpointDiskFull` | warning, critical | less than 10 %, less than 3 % of the disk is free |
| `MidpointHostDiskUsageHigh`, `MidpointHostDiskAlmostFull` | warning, critical | a file system on the server of a midPoint is 80 %, 90 % full |
| `MidpointHostDiskFullWithinDay` | warning | a file system on the server of a midPoint is more than half full and, at the rate of the last 6 hours, full in less than 24 hours |
| `MidpointBackupTooOld` | warning | the newest backup of the database, or of the midPoint home, is older than 26 hours |
| `MidpointBackupMissing` | critical | the backup repository answers and holds no backup |
| `MidpointBackupRepositoryUnreachable` | warning | the server could not read its backup repository for 30 minutes |
| `MidpointBackupLogNotShipped` | warning | finished segments of the database's write-ahead log wait and none has reached the repository for half an hour |
| `MidpointBackupRestoreTestFailed` | warning | the last restore test of the backups failed |
| `MidpointBackupRestoreTestTooOld` | warning | no restore test has passed for more than 8 days |
| `MidpointBackupStateNotReported` | warning | the state of the backups has not been written for half an hour |
| `MidpointRestarted` | info | the JVM of midPoint started in the last 30 minutes |
| `MidpointExporterLoginRefused` | warning | midPoint refuses the exporter's credentials |
| `MidpointExporterCollectorFailing` | warning | midPoint is up and accepts the login, but one part of it cannot be read |
| `MidpointExporterDroppingSamples` | warning | pushed samples were lost |

The three `MidpointHost…` alerts and the *Server* dashboard are for a midPoint on a plain server and
need [node_exporter](https://github.com/prometheus/node_exporter) there, delivered under the job
`midpoint-host` with the same `instance` (and `env`, `country`, ...) as the midPoint itself; the
playbook in [midpoint-ansible](https://github.com/lukas-pastva/midpoint-ansible) sets that up.
They exist because `MidpointDiskAlmostFull` sees a single file system, the one under midPoint's
working directory, while the logs and the database, which are what fills a disk, usually have
file systems of their own.

The seven `MidpointBackup…` alerts and the *Backups* row of the *Server* dashboard are for the
same kind of midPoint, when it is backed up by the scripts of midpoint-ansible (pgBackRest for
the database, restic for the midPoint home with the keystore). Those scripts write what the
backup repositories hold, and the result of a weekly restore test, into the textfile directory
of node_exporter, so the series arrive under the job `midpoint-host` too. A server without them
has none of these series and none of these alerts. "The backup script ran" is not what is
measured: the age is that of the newest backup the repository lists.

Every alert is per midPoint and carries its labels (`instance`, `env`, `country`, ...), so
Alertmanager can route production differently from test. When one exporter both is scraped and
pushes into the same Prometheus, every series exists twice and every alert fires twice: run one
of the two.

A routing that has been run with these rules: one notification per midPoint, `warning` and
`critical` to e-mail, `critical` also to SMS except for the demo environment and only in working
hours, `info` nowhere.

```yaml
time_intervals:
  - name: sms-hours
    time_intervals:
      - times: [{start_time: "08:00", end_time: "18:00"}]
        location: Europe/Bratislava
route:
  receiver: "null"
  routes:
    - matchers: ['alertname =~ "Midpoint.*"']
      group_by: [instance]
      routes:
        - receiver: sms                       # a night alert that still fires at 08:00 is sent then
          matchers: ['severity = "critical"', 'env != "demo"']
          active_time_intervals: [sms-hours]
          repeat_interval: 24h
          continue: true                      # ... and it goes to e-mail as well, at once
        - receiver: mail
          matchers: ['severity =~ "critical|warning"']
```

## Changing them

The JSON is generated. Edit [`generate.py`](generate.py) (Python 3, standard library only) and run
it; it writes `dashboards/` and the copies inside the chart. A few rules it follows:

- A single current value is a stat tile, not a chart. Ratios against a limit are bars on one scale.
- One unit per panel; never two y-axes.
- Green, yellow, orange and red mean good, warning, serious and critical, always next to a word,
  and are used for nothing else. Series get Grafana's own palette.
- On *All instances* a midPoint keeps its colour in every panel and under every filter (the
  palette is assigned by the name of the series, not by its position).
- What is zero when all is well gets an axis with a small soft maximum, so that a flat zero does
  not sit on an axis that runs to 100.
- Rates use a fixed 5-minute window, because the exporter reads midPoint once a minute.

```bash
python3 generate.py                # write the dashboards
python3 tools/check.py             # structure: ids, grid, every query selects the chosen midPoint
python3 tools/check.py --prometheus http://localhost:9090   # send every query to a Prometheus
python3 tools/check.py --loki http://localhost:3100 --instance midpoint.example.com   # and those in LogQL to a Loki
promtool check rules alerts/midpoint.rules.yml
promtool test rules alerts/midpoint.rules.test.yml
python3 -m unittest discover -s exporters     # the automation exporter, against a made-up API
```

## What has been tested

| Check | Result |
|---|---|
| Structure of the dashboards (`tools/check.py`) | 9 dashboards, 186 panels, 281 queries and 7 marks drawn across the graphs; the 8 dashboards for a Grafana without Loki ask no Loki, link to no logs and are what they were before the logs were tied in, but for the name of the variable of the midPoints on *Home* and *All instances*. A dashboard about one midPoint and a dashboard about several do not share the name of that variable, nor *Logs* the free filters with the others. In both sets: unique ids, no panel outside the grid or over another, every query selects the chosen midPoint (or, on *Home* and *All instances*, the filtered ones; the two about Alertmanager's notifications and the thirteen about the automation aside) and the data source variable |
| Every query, sent to Prometheus 3.17 (kube-prometheus-stack) holding three midPoints 4.11.2: the public demo, pushed by the exporter; one in Kubernetes, scraped; one on a plain server, scraped there with node_exporter by a Prometheus agent that forwards both | 269 sent for each of the three (those in LogQL go to Loki, below), none refused. For the demo three return nothing, as they should on that data (no open work item, no late task, no failed item), and so do the 33 of *Server*, which it has no metrics for; for the midPoint on the plain server all 33 of *Server* return data, the 11 of its *Backups* row included. Of the 57 of *Home* five return nothing while no alert fires and no approval waits: the two of *Firing now*, the two charts, which are empty at a single moment, and *Waiting since*. Where the automation exporter does not run, the thirteen about the automation return nothing |
| The dashboards in Grafana 13.4, looked at panel by panel with that data | All seven render (*Server* for the midPoint on the plain server, the only one with such metrics). Looking found what the query check could not: state timelines that were grey because Grafana ignores value mappings when the colour comes from thresholds, a tile that showed two values because `X or vector(0)` returns both, tables wider than their panel, titles cut off in narrow tiles (again in the *Backups* row of *Server*, now two rows of four), tasks with a five-second interval shown as a minute late. All fixed. On *Server* it found names of file systems cut to "/opt/midpoi…" (Grafana sizes them by the bar) and a CD drive among the disks. |
| The filters on *All instances*: environment narrowed to one value, the link from a row to the dashboards of that midPoint | The tiles, the table and the charts follow the filter; the link opens the chosen dashboard for that midPoint |
| *Home* in Grafana 13.4 with that data, at two moments: now, with nothing firing, and with the time range ended in the minutes when a test server's disk was 92 % full | Now: ALL CLEAR, three midPoints up, six incidents in seven days that took an hour together, ten minutes on average; the numbers agree with what Prometheus returns for the same queries. Then: CRITICAL, one critical and one warning in *Firing now* with the file system they are about, that midPoint first in the table with its disk in red. Looking found: titles cut off in six narrow tiles, headers cut off by the filter icons, the bars of two midPoints in red and green (Grafana's palette, and the colours of bad and good), a legend entry made of the text for an empty panel, and an alert of the last minutes missing from the timeline because it was drawn a step late. All fixed |
| The automation exporter: unit tests against a made-up API (`exporters/test_automation_exporter.py`), and its collector run once against the API of Ascender 25.7.3, reading only | 15 tests pass. Against Ascender: six playbooks and two workflows found, 16 and 6 runs, the same numbers by result as its database holds (Ascender's own metrics say 46 for the same moment, with approvals and project updates in); 38 requests for the first reading, 6 for the next |
| The row *What the automation did* in Grafana 13.4, with the exporter run from the chart next to Ascender 25.7.3 and real runs made there: a playbook that only reports, a workflow left waiting for its approval and then denied, and a playbook run while the exporter was stopped | Waiting: one approval and its age, one workflow running. After the denial: nothing waits, two runs of playbooks and one of a workflow, one failed, the same in the table and in the bar of that day. The run made while the exporter was stopped was counted when it came back; the same query without holding the last value lost it. The exporter's token (a system auditor's, scope read) was refused a change and a launch with 403. Looking found a table too short for eight templates (twice), a first reading refused because the network policy did not know the new pod yet (the next one now comes after 15 seconds, not a minute) and a pod that took 30 seconds to stop because it ignored SIGTERM. All fixed |
| The 19 queries in LogQL (those of *Logs*, the counts from the log on *Home* and *Golden signals*, and the marks), sent to Loki 3.7 (`tools/check.py --loki`) holding the logs of two of those midPoints: the one in Kubernetes, collected from the pod log by Alloy 1.23 with the rules above, and the one on a plain server, collected there by Alloy 1.22 and pushed | None refused. For the one in Kubernetes one returns nothing, as it should: it sends no journal. For the one on the server one returns nothing at the moment it was asked: the bars of warnings and errors, when the last five minutes held none |
| *Logs* in Grafana 13.4 with that data, for both midPoints | The tiles, the bars by level in the colours of the levels and by source, the table of classes (one class with 4032 warnings in a day on top), the table of units, and the records. With the level set to ERROR and a word typed into *Text*: one record left, a stack trace of 33 lines shown as that one record, the word marked in it. Looking found what the query check could not: bars on a scale show a single row as one block without its name, so the two lists are tables |
| *Logs* opened in Grafana 13.4 without naming a midPoint, with three midPoints in Prometheus of which two send logs | It opens on the first of the two and offers those two. Before 0.8.1 the list came from Prometheus and it opened, empty, on the third. Opened by a link that names the one without logs: that one is chosen, every tile says 0 and the charts that there is no record. Moved to a minute without a record: the chosen midPoint stays. Opened on a time range from before the logs: nobody on offer, no record anywhere and no error (with the list read again at every change of the range, moving there emptied it, dropped the chosen midPoint and left every panel with an error of Loki) |
| The links at the top of *Home* and *All instances* to the dashboards about one midPoint, in Grafana 13.4 with three midPoints of which two send logs | With *All* midPoints chosen, *Logs* opens on the first midPoint that sends logs, with its records; with two of three chosen on *All instances*, the links to *Home* keep the two. Before 0.8.3 the links handed *All* over: *Logs* then stayed empty, and the dashboards of metrics showed no data until their next refresh. The old address of *Logs* with *All* in it now shows the records of both midPoints. A free filter by a label of the metrics in the address of *Logs* is ignored, one by a label of the logs applies, and with it set no panel fails |
| The links above the records of *Logs*, in Grafana 13.4 | With two sources and a text chosen, over two days: *warnings and errors* set *Level* to WARN, ERROR and FATAL and left the sources, the text, the time range and the place on the page as they were; *errors* left the errors and the FATAL records of PostgreSQL; *everything* brought back All. A text with brackets, `&` and `#` in it is still the same text after a click |
| The logs on the other dashboards, in Grafana 13.4 with that data | *Golden signals* over a day: one red mark on every graph at the second midPoint logged its one ERROR, the record in the tooltip; the bars of warnings and errors next to the failed requests. *Server* over two days: the marks of the errors of PostgreSQL and the journal stand at the spikes of CPU and disk. *Home*: 1 and 28 in *Log errors* for the two midPoints with logs, nothing for the one without; a click on 28 opened *Logs* for that midPoint with ERROR and FATAL chosen and the same two days, and its tile said 28. *Logs gone silent*: 0. A click on the task *Cleanup* opened the 14 records that name it, a click on a resource with a space in its name the 7 that name that one. On *Logs* the three stretches in which the disk alert of the server was firing are drawn across the charts with its name |
| The alert rules: `promtool check rules`, and unit tests of fourteen scenarios (`alerts/midpoint.rules.test.yml`) | 35 rules valid, tests pass; loaded by the Prometheus Operator from the chart's `PrometheusRule` |
| The Helm chart | `helm lint`; installed by Argo CD next to kube-prometheus-stack 96.11: Grafana's sidecar loaded the dashboards into the folder, Prometheus loaded the rules. With `home.links` set, the rendered *Home* equals the generated one in everything but its links, and the other dashboards are untouched. With `automation.enabled`, the exporter read the API of Ascender in another namespace and Prometheus scraped it through the `ServiceMonitor` |

Not tested: more than three midPoints (ten lines in a chart read differently from three), a midPoint
cluster of several nodes, Grafana older than 13, *Logs* with a log pattern of midPoint other than
the default one or with more records than Loki returns at once, the marks for a midPoint with more than
a hundred errors in the time range, a click on a task or resource whose name holds `&` or `#`, *Logs gone silent*
with a collector that really stopped, a Grafana without Loki running the set made for it (that set is the
dashboards as they were tested before), and the counts of the automation exporter
across a clean-up of old jobs in a real installation (the exporter's side is in its tests). Of the alerts, five have fired on real data:
`MidpointExporterLoginRefused`, for a midPoint whose exporter account had no password yet;
`MidpointHostDiskUsageHigh` then `MidpointHostDiskAlmostFull`, when the 3 GB file system of the
midPoint home on a test server was filled to 87 % and then 93 % on purpose (both fired after their
waiting time, were delivered through Alertmanager, and resolved when the files were removed); and
`MidpointBackupLogNotShipped` then `MidpointBackupRestoreTestFailed`, when the database of that
server was kept from shipping its write-ahead log for 45 minutes (the first fired 37 minutes
after the stop, the second five minutes after a restore test failed on data that was too old;
both were delivered, and resolved within three minutes of the fix). The others are covered by the
unit tests, which feed them made-up series.

## Licence

[MIT](LICENSE). Evolveum and anybody else may take it, with or without changes.

This project is not affiliated with or endorsed by Evolveum. midPoint is a trademark of Evolveum.
