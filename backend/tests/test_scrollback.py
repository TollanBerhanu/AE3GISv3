"""What a terminal printed, kept for whoever comes back to it."""

from __future__ import annotations

from domain.scrollback import Scrollback


def kept(*printed: bytes, keep: int = 1000) -> Scrollback:
    s = Scrollback(keep)
    for data in printed:
        s.add(data)
    return s


def test_everything_comes_back_while_it_fits():
    assert kept(b"one\r\n", b"two \xc3", b"\xa9").replay() == "one\r\ntwo é".encode()


def test_only_the_last_part_is_kept_and_it_starts_with_a_line():
    s = kept(*(b"line %03d\r\n" % i for i in range(100)), keep=95)
    assert s.replay().startswith(b"line 091\r\n") and s.replay().endswith(b"line 099\r\n")
    # One long line is cut where it is: there is no better place.
    assert kept(b"a" * 50, b"b" * 50, keep=50).replay() == b"b" * 50


def test_an_editors_screen_comes_back_though_its_start_was_dropped():
    s = kept(b"$ vim\r\n", b"\x1b[?10", b"49h\x1b[?25l", *[b"text\r\n"] * 50, keep=60)
    assert s.replay().startswith(b"\x1b[?1049h\x1b[?25l")
    assert s.other_screen
    s.add(b"\x1b[?1049l\x1b[?25h")
    assert not s.other_screen
    # Switched back in what is kept: the replay gets there by itself.
    assert s.replay().startswith(b"\x1b[?1049h") and s.replay().endswith(b"\x1b[?25h")


def test_markers_say_whether_a_command_holds_the_shell():
    s = kept(b"motd\r\n")
    assert (s.markers, s.busy) == (False, False)
    s.add(b"\x1b]133;D;0\x07$ ")
    assert (s.markers, s.busy, s.exit) == (True, False, 0)
    s.typed(b"make\r")  # bash says itself when it starts
    s.add(b"make\r\n\x1b]133;C\x07")
    s.add(b"...\r\n" * 1000)  # the marker itself is long gone from what is kept
    assert s.busy
    s.add(b"\x1b]133;D;1")
    assert s.busy  # cut in the middle
    s.add(b"30\x07$ ")
    assert (s.busy, s.exit) == (False, 130)
    s.typed(b"\r")
    assert not s.busy
    s.add(b"\x1b]133;X\x07")
    assert s.over


def test_busybox_only_says_when_the_prompt_is_back():
    s = kept(b"\x1b]133;D\x07/ # ")
    s.typed(b"sleep 9")
    assert not s.busy
    s.typed(b"\r")
    assert s.busy
    s.add(b"\r\n")  # the last marker was read already, it says nothing new
    assert s.busy
    s.add(b"\x1b]133;D\x07/ # ")
    assert (s.busy, s.exit) == (False, None)
