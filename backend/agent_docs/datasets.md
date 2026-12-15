# Datasets (labelled captures for IDS / ML work)

A dataset **recipe** lives in the topology (`topology.datasets`, shown in the
user's Datasets panel). Recording it captures packets from one or more
**groups** of devices while scripted activity runs, then a build turns each
group's packets into labelled flows (NFStream), window features and per-node
count features (CSV/Parquet), one folder per group, with a README.

Tools: `list_datasets` → `draft_dataset` (create or replace a recipe; it opens
in the panel) → `record_dataset` (the lab must be deployed and nothing else
driving it: stop traffic, scenario and background runs first) → `wait_for_job`
/ `get_dataset` (status, what each group captured, label counts, download
links: the whole dataset, one group's, or tables only). `stop_run` ends a
recording early; what was captured is kept and built.

## The recipe

```
{ name, notes,
  groups:     [{name,
                members: {subnets, sites, types, purdue_levels, nodes, links,   # union
                          only_types, exclude},                                 # narrow, remove
                listen: devices | edge,
                filter: {mode: all|only|except, protocols: [tcp, udp, icmp, arp, dns, http,
                         https, ssh, telnet, ftp, smb, rdp, ntp, snmp, modbus, iec104, s7,
                         dnp3, opcua, mqtt, ospf, igmp],
                         peers: [{kind: node|group|subnet|site, id}],
                         ports: ["502", "8000-8100"], direction: both|in|out,
                         raw: "<tcpdump filter, ANDed>"},
                display_filter: "<Wireshark display filter, applied at build>",
                headers_only}],
  background: [{kind: repeat, node | group, command, every_s, label, to_group?}
               | {kind: run, node | group, command, label, to_group?}
               | {kind: traffic, flows: [{id, client, server, protocol, bitrate}], label}
               | {kind: traffic, group, to_group, protocol, bitrate, label}],
  steps:      [{kind: command, node, command, seconds?, label, also_from?: [nodes]}
               | {kind: wait, seconds}],                          # one after another
  labels:     [{name}],        # priority order: higher wins
  default_label: "unlabeled",  # what nothing explains
  rules:      [{from_nodes|null, to_nodes|null, protocol, port?, label}],
  options:    {duration_s?, window_s, warmup_s, tail_s, formats, chunk_minutes, …} }
```

- **Groups.** A group's devices are the union of its member lists (a subnet
  counts devices with a leg in it), then `only_types` keeps those types and
  `exclude` removes devices. `listen: devices` captures every link a member is
  on, once (at a host's end rather than its switch's); `listen: edge` only the
  links where the group meets the rest of the network (traffic in and out of
  it, few capture points). Groups may overlap; each is its own dataset folder.
- **Filters.** `filter` becomes a tcpdump capture filter (cheap: the kernel
  drops what it does not keep). Use `display_filter` (Wireshark syntax, e.g.
  `modbus.func_code == 5`) only when a capture filter cannot say it: it is
  applied when the dataset is built, and a rebuild can change it.
- Background items start together; steps start after them and run one at a
  time, each until its command ends (or `seconds`, a limit). With no steps,
  set `options.duration_s`.
- **Group activity.** A background `repeat`/`run` with `group` runs on every
  member; `{to}` in its command is an address from `to_group` (each member
  cycles through its own order, starts are spread over the first interval).
  `traffic` with `group` and `to_group` sends iperf3 from the members to the
  `to_group`'s.
- Use device, subnet and site ids from `get_topology`. Ids of groups, items
  and steps may be left empty.
- Long recordings are fine: each capture point writes a new pcap file every
  `chunk_minutes` straight to disk, and a recording stops by itself before
  the disk fills.

## How traffic gets its label

- Labels are free names (`recon`, `iec104-control`, `scada-poll`, `normal`…).
  When several match the same flow, the one higher in `labels` wins.
- A step's label covers traffic its device **starts** while the step runs. If
  the command reaches another host over `ssh` (`ssh root@10.0.5.20 '…'`), that
  host's traffic counts too; `also_from` adds more devices.
- A group activity's label covers what its members start while it runs (only
  toward the `to_group` when it has one).
- Traffic items label their own iperf3 connections exactly.
- Traffic no step starts (an HMI polling its PLC, routing, an IDS) needs a
  **rule**, e.g. `{from_nodes: [hmi], to_nodes: [plc], protocol: tcp, port: 2404,
  label: scada-poll}`; otherwise it gets the default label.

## Example (an office and a server LAN)

```
{ name: "Office day",
  groups: [{name: "Office", members: {subnets: [office]}, listen: devices,
            filter: {mode: except, protocols: [arp]}, headers_only: true},
           {name: "Servers edge", members: {subnets: [servers]}, listen: edge},
           {name: "Web only", members: {types: [web-server]},
            filter: {mode: only, protocols: [http, https]}}],
  background: [{kind: repeat, group: <Office id>, to_group: <Web only id>,
                command: "curl -s http://{to}/ >/dev/null", every_s: 30, label: browsing}],
  steps: [{kind: wait, seconds: 600},
          {kind: command, node: attacker, command: "nmap -sS 10.2.0.0/24", label: recon},
          {kind: wait, seconds: 600}],
  labels: [{name: recon}, {name: browsing}],
  default_label: normal }
```
