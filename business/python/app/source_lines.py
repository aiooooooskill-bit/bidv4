"""The line numbering used by the native file-read tool for parsed sources."""
from collections.abc import Iterator
from typing import TextIO


def _strip_terminal_cr(line: str) -> str:
    return line[:-1] if line.endswith('\r') else line


def split_source_lines(text: str) -> list[str]:
    """Split at LF only, without a phantom line after a final LF."""
    lines = text.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    return [_strip_terminal_cr(line) for line in lines]


def iter_source_lines(stream: TextIO) -> Iterator[str]:
    """Streaming equivalent of split_source_lines; the stream must preserve CR."""
    pending = ''
    while chunk := stream.read(65536):
        pieces = (pending + chunk).split('\n')
        yield from (_strip_terminal_cr(line) for line in pieces[:-1])
        pending = pieces[-1]
    if pending:
        yield _strip_terminal_cr(pending)
