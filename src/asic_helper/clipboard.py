"""Copies text with a program of the operating system, if there's one that works here."""

import os
import shutil
import subprocess


def copy_command() -> list[str] | None:
    if shutil.which("clip.exe"):  # Windows, from WSL
        return ["clip.exe"]
    if shutil.which("pbcopy"):
        return ["pbcopy"]
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return ["wl-copy"]
    if os.environ.get("DISPLAY") and shutil.which("xclip"):
        return ["xclip", "-selection", "clipboard"]
    return None


def missing_program() -> str:
    """What to install, if there's a desktop but nothing to copy with."""
    if copy_command():
        return ""
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wl-clipboard"
    return "xclip" if os.environ.get("DISPLAY") else ""


def copy(text: str) -> bool:
    """Returns whether it worked."""
    command = copy_command()
    if not command:
        return False
    # clip.exe would take UTF-8 for an old Windows encoding. It recognizes UTF-16 by the first bytes.
    data = text.encode("utf-16" if command[0] == "clip.exe" else "utf-8")
    try:
        subprocess.run(
            command,
            input=data,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return True
