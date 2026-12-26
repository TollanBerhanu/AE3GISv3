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
  groups:   [{id?, name,
              members: {subnets, sites, types, purdue_levels, nodes, links,   # union
                        only_types, exclude},                                 # narrow, remove
              listen: devices | edge,
              filter: {mode: all|only|except,
                       protocols: [tcp, udp, icmp, arp, dns, http, https, ssh, telnet, ftp,
                                   smb, rdp, ntp, snmp, modbus, iec104, s7, dnp3, opcua,
                                   mqtt, ospf, igmp],
                       ports: ["502", "8000-8100"],         # with protocols: one list
                       peers: [{kind: node|group|subnet|site, id}],
                       direction: both|in|out,
                       raw: "<tcpdump filter, ANDed>"},
              display_filter: "<Wireshark display filter, applied at build>",
              headers_only}],
  activity: [{kind: command, on: <targets>, command, to?: <targets>, repeat_s?,
              start: after|with, stop: exit|after|end, seconds?, label, also?: <targets>}
             | {kind: traffic, on: <targets>, to: <targets>, protocol: tcp|udp,
                bitrate: "1M", start, stop: after|end, seconds?, label}
             | {kind: everyday, on: <targets>, to: <targets>, service: web|dns|modbus,
                pace: quiet|normal|busy, seed, start, stop: after|end, seconds?, label}
             | {kind: wait, seconds}],
  labels:   [{name}],          # priority order: higher wins
  default_label: "unlabeled",  # what nothing explains
  rules:    [{a: <targets>, b: <targets>, protocol, port?, label}],   # empty side: any device
  options:  {duration_s?, window_s, warmup_s, tail_s, formats, chunk_minutes, …} }

<targets> = {nodes: [device ids], groups: [group ids], subnets: [subnet ids]}
```

- **Groups.** A group's devices are the union of its member lists (a subnet
  counts devices with a leg in it), then `only_types` keeps those types and
  `exclude` removes devices. `listen: devices` captures every link a member is
  on, once (at a host's end rather than its switch's); `listen: edge` only the
  links where the group meets the rest of the network (traffic in and out of
  it, few capture points). Groups may overlap; each is its own dataset folder.
- **Filters.** `filter` becomes a tcpdump capture filter (cheap: the kernel
  drops what it does not keep). `protocols` and `ports` are one list: `only`
  keeps any of them, `except` drops them, `all` ignores them; a port matches
  either end. Use `display_filter` (Wireshark syntax, e.g.
  `modbus.func_code == 5`) only when a capture filter cannot say it: it is
  applied when the dataset is built, and a rebuild can change it.
- **Targets** name devices: by id, every member of a capture group, every host
  of a subnet (routers and switches only when named by id or in a group).
- **The timeline.** Items play in order. Each starts `after` the previous one
  ends (items running till the end never hold the next back) or `with` it,
  and stops when it `exit`s, `after` `seconds`, or at the `end`. A repeating
  command (`repeat_s`: again that many seconds after each run) and
  traffic never exit by themselves: give them `stop: after` or `end`. When
  nothing ends by itself, set `options.duration_s`.
- **Commands** run on every device of `on`. `{target}` in a command is the address
  of a device of `to`: without `repeat_s` the command runs once per target, in
  order (`nmap {target}` scans each; `{to}`, its older name, still works); with it, each device cycles through the
  targets in its own order, starts spread over the first interval. A command
  on several devices that stops when it exits ends once all of them finished.
- **Traffic** sends iperf3 from the devices of `on` to those of `to`
  (round-robin), `bitrate` per flow.
- **Everyday traffic** is the "normal" baseline: every device of `on` asks the
  service that really runs on every device of `to` (web pages, DNS lookups,
  Modbus reads, never writes) at random moments; the same `seed` repeats the
  pattern. Start the service first: a device that does not answer is named in
  the recording, and nothing is faked.
- Use device, subnet and site ids from `get_topology`. Ids of groups and
  activity items may be left empty, but give a group an id to name it in
  targets. Older recipes with `background` / `steps` still work (read as a
  timeline).
- Long recordings are fine: each capture point writes a new pcap file every
  `chunk_minutes` straight to disk, and a recording stops by itself before
  the disk fills.

## How traffic gets its label

- Labels are free names (`recon`, `iec104-control`, `scada-poll`, `normal`…).
  When several match the same flow, the one higher in `labels` wins.
- An item's label covers traffic its devices **start** while it runs. If the
  command reaches another host over `ssh` (`ssh root@10.0.5.20 '…'`), that
  host's traffic counts too; `also` adds more devices (a bot it controls).
  With `to`, only traffic toward the targets.
- Traffic items (iperf3 and everyday) label their own connections exactly, and
  only those: an HMI that already polls the same PLC keeps its own label.
- Traffic no item starts (an HMI polling its PLC, routing, an IDS) needs a
  **rule**, e.g. `{a: {nodes: [hmi]}, b: {nodes: [plc]}, protocol: tcp,
  port: 2404, label: scada-poll}`; otherwise it gets the default label.

## Example (an office and a server LAN)

```
{ name: "Office day",
  groups: [{id: office, name: "Office", members: {subnets: [office]}, listen: devices,
            filter: {mode: except, protocols: [arp]}, headers_only: true},
           {id: srv-edge, name: "Servers edge", members: {subnets: [servers]}, listen: edge},
           {id: web, name: "Web only", members: {types: [web-server]},
            filter: {mode: only, protocols: [http, https]}}],
  activity: [{kind: command, on: {groups: [office]}, to: {groups: [web]},
              command: "curl -s http://{target}/ >/dev/null", repeat_s: 30, stop: end,
              label: browsing},
             {kind: wait, seconds: 600},
             {kind: command, on: {nodes: [attacker]}, to: {subnets: [servers]},
              command: "nmap -sS {target}", label: recon},
             {kind: wait, seconds: 600}],
  labels: [{name: recon}, {name: browsing}],
  default_label: normal }
```
