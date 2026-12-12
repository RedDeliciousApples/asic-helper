"""Headings in texts that are shown both in the TUI and as plain output."""

from rich.text import Text

_MARK = "## "


def heading(title: str) -> str:
    return f"{_MARK}{title}"


def styled(text: str) -> Text:
    """With bold headings, for the TUI."""
    result = Text()
    for i, line in enumerate(text.split("\n")):
        result.append("\n" if i else "")
        result.append(line.removeprefix(_MARK), style="bold" if line.startswith(_MARK) else "")
    return result


def plain(text: str, color: bool) -> str:
    """With bold headings if it's a terminal."""
    start, end = ("\x1b[1m", "\x1b[0m") if color else ("", "")
    return "\n".join(
        f"{start}{line.removeprefix(_MARK)}{end}" if line.startswith(_MARK) else line
        for line in text.split("\n")
    )
