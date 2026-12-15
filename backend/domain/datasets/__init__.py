"""Datasets (pure logic): a recording's timeline, its activity ledger, labels,
packet headers, features and the bundle's manifest.

A *recipe* (frontend-owned, sent inline) names capture points, activity blocks
with labels, labeling rules and outputs. A *recording* (services/datasets)
plays it and writes the *ledger*: what each block ran, where, and when. A
*build* turns the recording's pcaps into flows (NFStream), window and count
features, and labels each from the ledger and the rules.

Nothing here does I/O beyond reading a pcap file it is handed; the worker that
builds datasets imports only this package (and NFStream / pyarrow).
"""
