from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .configuration import validate_config
from .errors import CitadelleError
from .generator import generate_bundle
from .io import dump_yaml, load_yaml
from .secrets import (
    empty_secrets,
    generate_internal_secrets,
    import_env_secrets,
    load_secrets,
    missing_secret_paths,
)
from .wizard import configure


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="citadelle")
    parser.add_argument("--version", action="version", version=__version__)
    subcommands = parser.add_subparsers(dest="command", required=True)

    configure_command = subcommands.add_parser(
        "configure", help="Interactively configure a new Citadelle"
    )
    configure_command.add_argument("--config", type=Path, default=Path("citadelle.yml"))
    configure_command.add_argument("--secrets", type=Path, default=Path("citadelle.secrets.yml"))
    configure_command.add_argument("--force", action="store_true")

    validate = subcommands.add_parser("validate", help="Validate the configuration")
    validate.add_argument("--config", type=Path, default=Path("citadelle.yml"))
    validate.add_argument("--secrets", type=Path, default=Path("citadelle.secrets.yml"))

    initialize = subcommands.add_parser("init-secrets", help="Create the secrets file")
    initialize.add_argument("--config", type=Path, default=Path("citadelle.yml"))
    initialize.add_argument("--secrets", type=Path, default=Path("citadelle.secrets.yml"))
    initialize.add_argument(
        "--generate-internal",
        action="store_true",
        help="Generate missing internal secrets",
    )

    import_command = subcommands.add_parser(
        "import-secrets", help="Import secrets from legacy .env files"
    )
    import_command.add_argument("--config", type=Path, default=Path("citadelle.yml"))
    import_command.add_argument("--secrets", type=Path, default=Path("citadelle.secrets.yml"))
    import_command.add_argument(
        "--services-dir",
        type=Path,
        required=True,
        help="Path to the legacy services directory containing the .env files",
    )

    generate = subcommands.add_parser("generate", help="Generate the installation bundle")
    generate.add_argument("--config", type=Path, default=Path("citadelle.yml"))
    generate.add_argument("--secrets", type=Path, default=Path("citadelle.secrets.yml"))
    generate.add_argument("--output", type=Path, default=Path("build/citadelle"))

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "configure":
            generated = configure(args.config, args.secrets, args.force)
            print(f"Configuration created: {args.config}")
            print(f"Secrets created: {args.secrets}")
            if generated:
                print("Internal secrets generated: " + ", ".join(generated))
            return 0

        config = validate_config(load_yaml(args.config))
        if args.command == "init-secrets":
            data = load_secrets(args.secrets) if args.secrets.exists() else empty_secrets(config)
            generated = generate_internal_secrets(data, config) if args.generate_internal else []
            dump_yaml(args.secrets, data, mode=0o600)
            print(f"Secrets ready: {args.secrets}")
            if generated:
                print("Internal secrets generated: " + ", ".join(generated))
            return 0

        if args.command == "import-secrets":
            imported, missing = import_env_secrets(config, args.services_dir, args.secrets)
            print(f"Secrets imported: {len(imported)}")
            if imported:
                print("Imported keys: " + ", ".join(imported))
            if missing:
                print("Keys to fill in: " + ", ".join(missing))
            return 0

        secrets = load_secrets(args.secrets)
        missing = missing_secret_paths(config, secrets)
        if args.command == "validate":
            if missing:
                raise CitadelleError("Missing required secrets:\n- " + "\n- ".join(missing))
            print("Configuration and secrets are valid.")
            return 0

        manifest = generate_bundle(config, secrets, args.output)
        print(f"Bundle generated: {args.output}")
        print(f"Files: {len(manifest['files'])}")
        return 0
    except CitadelleError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
