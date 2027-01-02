"""Sign-in tokens in addresses stay out of the request log."""

from __future__ import annotations

import logging

import pytest


@pytest.mark.parametrize(
    ("logger", "message", "args"),
    [
        (
            "uvicorn.access",
            '%s - "%s %s HTTP/%s" %d',
            ("1.2.3.4:5", "GET", "/x/pcap?follow=true&token=s3cret&a=1", "1.1", 200),
        ),
        ("uvicorn.error", '%s - "WebSocket %s" [accepted]', ("1.2.3.4:5", "/ws/t?token=s3cret")),
        ("uvicorn.error", "%s", ("/ws/t/exec/h?browser=s3cret&token=s3cret",)),
    ],
)
def test_tokens_are_not_logged(client, caplog, logger, message, args):
    log = logging.getLogger(logger)
    log.setLevel(logging.INFO)
    log.addHandler(caplog.handler)
    try:
        log.info(message, *args)
    finally:
        log.removeHandler(caplog.handler)
    assert "token=***" in caplog.text and "s3cret" not in caplog.text
