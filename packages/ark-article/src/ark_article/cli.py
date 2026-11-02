"""The `ark-article` command: an MCP stdio server started by the host."""

import argparse
import os
import sys
from pathlib import Path

from ark_article.config import ConfigError, load_settings
from ark_article.server import create_server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="ark-article")
    parser.add_argument(
        "--env-file",
        type=Path,
        help="the knowledge base's .env, as for ark-bili; read at startup (no keys are used yet)",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.env_file, os.environ)
    except ConfigError as e:
        sys.exit(f"ark-article: {e}")
    create_server(settings).run("stdio")
