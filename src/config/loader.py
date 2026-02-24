"""TOML configuration loader with startup validation.

Loads three split TOML config files (database.toml, vlans.toml, logging.toml)
from a configurable directory, merges them, validates using pydantic models,
and returns a typed AppConfig instance.

On any error (missing file, missing required field, invalid value), prints a
clear message to stderr and calls sys.exit(1) — rejecting startup immediately.
"""

import sys
import tomllib
from pathlib import Path

from pydantic import ValidationError

from src.models.config import AppConfig


def load_config(config_dir: str = "/etc/radius-rebalancer") -> AppConfig:
    """Load and validate the application configuration from split TOML files.

    Reads three files from config_dir:
      - database.toml  — database connection settings
      - vlans.toml     — VLAN definitions (array of tables)
      - logging.toml   — logging settings

    Args:
        config_dir: Path to the directory containing the TOML config files.
                    Default is /etc/radius-rebalancer (production path).
                    Override during development: load_config("config")

    Returns:
        Validated AppConfig instance with all configuration sections populated.

    Raises:
        SystemExit(1): On any missing file or validation error.
    """
    dir_path = Path(config_dir)
    config_files = {
        "database": dir_path / "database.toml",
        "vlans": dir_path / "vlans.toml",
        "logging": dir_path / "logging.toml",
    }

    merged: dict = {}

    for section_name, file_path in config_files.items():
        try:
            with open(file_path, "rb") as f:  # tomllib REQUIRES binary mode ("rb")
                raw = tomllib.load(f)
        except FileNotFoundError:
            print(
                f"ERROR: Config file not found: {file_path}\n"
                f"  Expected at: {file_path.resolve()}",
                file=sys.stderr,
            )
            sys.exit(1)

        merged.update(raw)

    try:
        config = AppConfig(**merged)
    except ValidationError as e:
        print(
            "ERROR: Configuration validation failed. Fix the following fields:",
            file=sys.stderr,
        )
        for error in e.errors():
            field = " -> ".join(str(loc) for loc in error["loc"])
            message = error["msg"]
            print(f"  {field}: {message}", file=sys.stderr)
        sys.exit(1)

    return config
