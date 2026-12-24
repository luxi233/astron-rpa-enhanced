"""Metadata registration entry point for astronverse-desktop-probe."""

from __future__ import annotations

from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.config import config
from astronverse.baseline.config.config import load_config
from astronverse.desktop_probe.probe import DesktopProbe


def get_version() -> str:
    return "1.0.1"


if __name__ == "__main__":
    config.set_config_file("config.yaml")
    atomicMg.register(DesktopProbe, version=get_version())
    atomicMg.meta()
    load_config("config.yaml")
