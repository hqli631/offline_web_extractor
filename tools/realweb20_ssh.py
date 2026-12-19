"""SSH transport pinned to the server key explicitly confirmed by the user."""
import base64
import hashlib
from pathlib import Path

import paramiko


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HOST = "jq1.9gpu.com"
EXPECTED_PORT = 12200
EXPECTED_SHA256 = "t7kwJFZPvLgXq9gW4dDThew/XfwYAPPdrIa7mFHJHdc"


class PinnedHostKey(paramiko.MissingHostKeyPolicy):
    def missing_host_key(self, client, hostname, key):
        fingerprint = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii").rstrip("=")
        if hostname not in (EXPECTED_HOST, f"[{EXPECTED_HOST}]:{EXPECTED_PORT}") or fingerprint != EXPECTED_SHA256:
            raise paramiko.SSHException("Pinned host identity mismatch")


def connect():
    values = dict(
        line.split("=", 1)
        for line in (ROOT / ".env.stage5-ssh").read_text(encoding="utf-8-sig").splitlines()
        if "=" in line
    )
    if values.get("SSH_HOST") != EXPECTED_HOST or int(values.get("SSH_PORT", "0")) != EXPECTED_PORT:
        raise RuntimeError("Configured SSH endpoint does not match the approved host")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(PinnedHostKey())
    try:
        client.connect(
            EXPECTED_HOST,
            port=EXPECTED_PORT,
            username=values["SSH_USER"],
            password=values["SSH_PASSWORD"],
            look_for_keys=False,
            allow_agent=False,
            timeout=15,
            auth_timeout=20,
            banner_timeout=15,
        )
    except Exception as exc:
        client.close()
        raise RuntimeError(type(exc).__name__ + " (credential detail suppressed)") from None
    return client
