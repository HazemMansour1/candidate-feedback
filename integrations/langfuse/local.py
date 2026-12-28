"""Start or stop the optional Langfuse dashboard with per-user credentials."""

import argparse
import os
import secrets
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop", "status", "password"])
    action = parser.parse_args().action
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config"))
    config = root / "candidate-feedback" / "langfuse.env"
    if not config.exists():
        if action != "start":
            parser.error("Run start first.")
        config.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with config.open("x", encoding="utf-8") as file:
            if os.name != "nt":
                config.chmod(0o600)
            for key in ("DB", "CLICKHOUSE", "STORAGE", "REDIS", "SALT", "AUTH", "ENCRYPTION"):
                print(f"LF_{key}={secrets.token_hex(32)}", file=file)
            print(f"LF_PASSWORD={secrets.token_hex(16)}", file=file)
            print(f"LF_PUBLIC_KEY=pk-lf-{secrets.token_hex(16)}", file=file)
            print(f"LF_SECRET_KEY=sk-lf-{secrets.token_hex(32)}", file=file)

    if action == "password":
        for line in config.read_text(encoding="utf-8").splitlines():
            if line.startswith("LF_PASSWORD="):
                print(line.partition("=")[2])
                return
        parser.error("Local password missing.")

    commands = {"start": ["up", "-d"], "stop": ["stop"], "status": ["ps", "-a"]}
    subprocess.run(
        ["docker", "compose", "--env-file", str(config), *commands[action]],
        cwd=Path(__file__).resolve().parent,
        check=True,
    )


if __name__ == "__main__":
    main()
