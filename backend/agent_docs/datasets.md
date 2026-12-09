# Datasets (labelled captures for IDS / ML work)

A dataset **recipe** lives in the topology (`topology.datasets`, shown in the
user's Datasets panel). Recording it captures packets while scripted activity
runs, then a build turns the pcaps into labelled flows (NFStream), window
features and per-node count features (CSV/Parquet), with a README.

Tools: `list_datasets` → `draft_dataset` (create or replace a recipe; it opens
in the panel) → `record_dataset` (the lab must be deployed and nothing else
driving it: stop traffic, scenario and background runs first) → `wait_for_job`
/ `get_dataset` (status, label counts, download link). `stop_run` ends a
recording early; what was captured is kept and built.

## The recipe

```
{ name, notes,
  capture:    [{target: {kind: link, connection_id} | {kind: node, node_id}
                         | {kind: interface, node_id, interface}, filter, headers_only}],
  background: [{kind: repeat, node, command, every_s, label}      # a loop, the whole time
               | {kind: run, node, command, label}                # kept running
               | {kind: traffic, flows: [{id, client, server, protocol, bitrate}], label}],
  steps:      [{kind: command, node, command, seconds?, label, also_from?: [nodes]}
               | {kind: wait, seconds}],                          # one after another
  labels:     [{name}],        # priority order: higher wins
  default_label: "unlabeled",  # what nothing explains
  rules:      [{from_nodes|null, to_nodes|null, protocol, port?, label}],
  options:    {duration_s?, window_s, warmup_s, tail_s, formats, …} }
```

- Background items start together; steps start after them and run one at a
  time, each until its command ends (or `seconds`, a limit). With no steps,
  set `options.duration_s`.
- Use device ids from `get_topology` for `node`, `client`, `server`,
  `from_nodes`/`to_nodes`, `also_from`. Ids of capture points, items and steps
  may be left empty.

## How traffic gets its label

- Labels are free names (`recon`, `iec104-control`, `scada-poll`, `normal`…).
  When several match the same flow, the one higher in `labels` wins.
- A step's label covers traffic its device **starts** while the step runs. If
  the command reaches another host over `ssh` (`ssh root@10.0.5.20 '…'`), that
  host's traffic counts too; `also_from` adds more devices.
- Traffic items label their own iperf3 connections exactly.
- Traffic no step starts (an HMI polling its PLC, routing, an IDS) needs a
  **rule**, e.g. `{from_nodes: [hmi], to_nodes: [plc], protocol: tcp, port: 2404,
  label: scada-poll}`; otherwise it gets the default label.
- Capture where an IDS would look (a SPAN port, the link to a switch). Several
  points each give their own flows.

## Example (ICS scenario B)

```
{ name: "IEC-104 breaker attack",
  capture: [{target: {kind: link, connection_id: <ot-sw ↔ ids>}}],
  background: [{kind: repeat, node: hmi, command: "c104-poll 10.0.3.50",
                every_s: 2, label: scada-poll}],
  steps: [{kind: wait, seconds: 30},
          {kind: command, node: attacker, command: "nmap -sn 10.0.5.0/24", label: recon},
          {kind: command, node: attacker, label: iec104-control,
           command: "sshpass -p pass ssh root@10.0.5.20 'c104-cmd 10.0.3.50 open'"},
          {kind: wait, seconds: 20}],
  labels: [{name: iec104-control}, {name: recon}, {name: scada-poll}],
  default_label: normal,
  rules: [{from_nodes: [hmi], to_nodes: [plc], protocol: tcp, port: 2404, label: scada-poll}] }
```
