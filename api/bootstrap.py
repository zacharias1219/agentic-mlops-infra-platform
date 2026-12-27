"""Start a loopback rehearsal after local state and ephemeral credentials arrive."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def wait(path):
    for _ in range(180):
        if path.is_file():
            return
        time.sleep(1)
    raise TimeoutError("Missing local rehearsal inputs")


def serve(folder, port):
    return [
        "mlflow",
        "models",
        "serve",
        "-m",
        str(folder.resolve()),
        "--env-manager",
        "local",
        "--host",
        "127.0.0.1",
        "-p",
        str(port),
    ]


if __name__ == "__main__":
    if sys.argv[1] == "model":
        from api.registry.models import verify

        folder = Path(".local/download")
        receipt = Path(".local/registration.json")
        wait(receipt)
        verify(folder, json.loads(receipt.read_text()))
        # Present when .env has accounts that only the first workspace may use.
        starter = Path(".local/builtin")
        if (starter / "registration.json").is_file():
            verify(
                starter / "download",
                json.loads((starter / "registration.json").read_text()),
                "local/churn",
            )
            subprocess.Popen(serve(starter / "download", 18502))
        command = serve(folder, 18501)
        os.execvp(command[0], command)
    secret = Path("/dev/shm/session")
    wait(secret)
    config = json.loads(secret.read_bytes())
    secret.unlink()
    for name in ("WANDB_API_KEY", "ANTHROPIC_API_KEY", "TIGER_READ_DSN"):
        os.environ[name] = config[name]
    os.execvp(
        "uvicorn", ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--no-access-log"]
    )
