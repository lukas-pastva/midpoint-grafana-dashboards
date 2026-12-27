# midpoint-grafana-dashboards

Grafana dashboards and Prometheus alert rules for [midPoint](https://evolveum.com/midpoint/), the
open source identity governance and administration platform by Evolveum. They read the metrics of
[midpoint-exporter](https://github.com/lukas-pastva/midpoint-exporter), scraped or pushed.

| Dashboard | Answers |
|---|---|
| **midPoint / Golden signals** | Is midPoint serving its users, and how close is it to its limits? Latency, traffic, errors and saturation on one page. Start here. |
| **midPoint / Identity governance** | What does midPoint manage? Users by status, resources and their availability, accounts by synchronization situation, accounts without an owner, open approvals and how long the oldest one waits, certification campaigns. |
| **midPoint / Tasks** | Did reconciliation, import and live synchronization run, how did they end, how long did they take, which one is late? |
| **midPoint / JVM and Tomcat** | Memory and garbage collection, CPU, threads, open files, disk, Tomcat's thread pool, connections and sessions. |
| **midPoint / Exporter** | Is the monitoring itself healthy? Collectors, what the monitoring costs midPoint, whether midPoint accepts the exporter's login, the push queue. |

Every dashboard has three variables: the data source, `job` and `instance` (the midPoint to look
at), and links to the other four that keep the time range and the selection.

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
| `MidpointRestarted` | info | the JVM of midPoint started in the last 30 minutes |
| `MidpointExporterLoginRefused` | warning | midPoint refuses the exporter's credentials |
| `MidpointExporterCollectorFailing` | warning | midPoint is up and accepts the login, but one part of it cannot be read |
| `MidpointExporterDroppingSamples` | warning | pushed samples were lost |

When the exporter both is scraped and pushes into the same Prometheus, every series exists under
two jobs and every alert fires twice. Run one of the two, or give the pushed series their own
`job` and drop one of them in the alert routing.

## Changing them

The JSON is generated. Edit [`generate.py`](generate.py) (Python 3, standard library only) and run
it; it writes `dashboards/` and the copies inside the chart. A few rules it follows:

- A single current value is a stat tile, not a chart. Ratios against a limit are bars on one scale.
- One unit per panel; never two y-axes.
- Green, yellow, orange and red mean good, warning, serious and critical, always next to a word,
  and are used for nothing else. Series get Grafana's own palette.
- Rates use a fixed 5-minute window, because the exporter reads midPoint once a minute.

```bash
python3 generate.py                # write the dashboards
python3 tools/check.py             # structure: ids, grid, every query selects the chosen midPoint
python3 tools/check.py --prometheus http://localhost:9090   # send every query to a Prometheus
promtool check rules alerts/midpoint.rules.yml
promtool test rules alerts/midpoint.rules.test.yml
```

## What has been tested

| Check | Result |
|---|---|
| Structure of the dashboards (`tools/check.py`) | 5 dashboards, 96 panels, 144 queries: unique ids, no panel outside the grid or over another, every query selects the chosen midPoint and the data source variable |
| Every query, sent to Prometheus 3 holding metrics pushed by midpoint-exporter 0.1 from the public demo of midPoint 4.11.2 | 144 sent, none refused. Three return nothing, as they should on that data: the demo has no open work item, no late task and no failed item |
| The alert rules: `promtool check rules`, and unit tests of seven scenarios (`alerts/midpoint.rules.test.yml`) | 24 rules valid, tests pass; loaded into the same Prometheus, every rule evaluates and none fires on the demo |
| The Helm chart | `helm lint`; the rendered `PrometheusRule` passes the same check and unit tests, the ConfigMaps carry the same JSON as `dashboards/` |

Not tested: how the panels look in Grafana. The queries are verified, the rendering of the panels
is not yet.

## Licence

[MIT](LICENSE). Evolveum and anybody else may take it, with or without changes.

This project is not affiliated with or endorsed by Evolveum. midPoint is a trademark of Evolveum.
