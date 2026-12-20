#!/usr/bin/env python3
"""Patch repository.yaml and antigravity/config.yaml for the generated #beta branch."""

from __future__ import annotations

import argparse
import re
from pathlib import Path


def _sub_once(text: str, pattern: str, repl: str, label: str) -> str:
    updated, count = re.subn(pattern, repl, text, count=1, flags=re.MULTILINE)
    if count != 1:
        raise ValueError(f"Expected 1 match for {label}, got {count}")
    return updated


def patch_beta_metadata(repo_root: Path, beta_version: str) -> None:
    """Apply #beta channel metadata overrides in place under `repo_root`."""
    version = beta_version.strip()
    if not version:
        raise ValueError("beta_version must be non-empty")

    repo_yaml = repo_root / "repository.yaml"
    repo_txt = repo_yaml.read_text(encoding="utf-8")
    repo_txt = _sub_once(
        repo_txt,
        r"^name: .+$",
        "name: Antigravity Home Assistant Apps (Beta)",
        "repository.yaml name",
    )
    repo_yaml.write_text(repo_txt, encoding="utf-8")

    cfg_yaml = repo_root / "antigravity" / "config.yaml"
    cfg_txt = cfg_yaml.read_text(encoding="utf-8")
    cfg_txt = _sub_once(
        cfg_txt,
        r"^name: .+$",
        "name: Google Antigravity (Beta)",
        "config.yaml name",
    )
    cfg_txt = _sub_once(
        cfg_txt,
        r'^version: "[^"]+"$',
        f'version: "{version}"',
        "config.yaml version",
    )
    cfg_txt = _sub_once(
        cfg_txt,
        r"^panel_title: .+$",
        "panel_title: Antigravity Beta",
        "config.yaml panel_title",
    )
    if not re.search(r"^stage: ", cfg_txt, flags=re.MULTILINE):
        cfg_txt = _sub_once(
            cfg_txt,
            r"^startup: services$",
            "startup: services\nstage: experimental",
            "config.yaml stage",
        )
    cfg_txt = _sub_once(
        cfg_txt,
        r'^  instance_name: "[^"]+"$',
        '  instance_name: "home-assistant-beta"',
        "config.yaml instance_name",
    )
    cfg_yaml.write_text(cfg_txt, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Patch repo metadata for the generated #beta branch.")
    parser.add_argument("--repo-root", default=".", help="Path to the checked-out repository root.")
    parser.add_argument("--beta-version", required=True, help="Beta version string (e.g. 1.10.2-beta.42).")
    args = parser.parse_args(argv)
    patch_beta_metadata(Path(args.repo_root), args.beta_version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
