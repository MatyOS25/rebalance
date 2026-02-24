"""TOML configuration loader with startup validation.

Loads split TOML config files (database.toml, vlans.toml, logging.toml, and
optionally monitoring.toml) from a configurable directory, merges them,
validates using pydantic models, and returns a typed AppConfig instance.

On any error (missing required file, missing required field, invalid value),
prints a clear message to stderr and calls sys.exit(1) — rejecting startup
immediately. monitoring.toml is optional — MonitoringConfig defaults apply.
"""

import sys
import tomllib
from pathlib import Path

from pydantic import ValidationError

from src.models.config import AppConfig


def load_config(config_dir: str = "/etc/radius-rebalancer") -> AppConfig:
    """Load and validate the application configuration from split TOML files.

    Reads files from config_dir:
      - database.toml  — database connection settings (required)
      - vlans.toml     — VLAN definitions (array of tables) (required)
      - logging.toml   — logging settings (required)
      - monitoring.toml — monitoring daemon settings (optional)

    Args:
        config_dir: Path to the directory containing the TOML config files.
                    Default is /etc/radius-rebalancer (production path).
                    Override during development: load_config("config")

    Returns:
        Validated AppConfig instance with all configuration sections populated.

    Raises:
        SystemExit(1): On any missing required file or validation error.
    """
    dir_path = Path(config_dir)
    config_files = {
        "database": dir_path / "database.toml",
        "vlans": dir_path / "vlans.toml",
        "logging": dir_path / "logging.toml",
    }
    optional_config_files = {
        "monitoring": dir_path / "monitoring.toml",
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

    for section_name, file_path in optional_config_files.items():
        try:
            with open(file_path, "rb") as f:  # tomllib REQUIRES binary mode ("rb")
                raw = tomllib.load(f)
            merged.update(raw)
        except FileNotFoundError:
            # Optional — MonitoringConfig defaults are sufficient without the file
            print(
                f"DEBUG: Optional config file not found: {file_path} — using defaults",
                file=sys.stderr,
            )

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
