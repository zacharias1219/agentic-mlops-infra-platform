"""Test HTTPS cookies, expiry, rotation and throttling in a temporary database."""

import os
from pathlib import Path

os.environ["WORKSPACE_ORIGIN"] = "https://pilot.example.test"
from scratch import database

password = "owner password for this check"
with database(password) as conn:
    from fastapi.testclient import TestClient
    from api import auth
    from api.main import app

    def sign_in(word=password, name="owner"):
        return c.post("/api/login", json={"name": name, "password": word})

    with TestClient(app, base_url=auth.origin) as c:
        result = sign_in()
        assert result.is_success and "__Host-workspace=" in result.headers["set-cookie"]
        assert "Secure" in result.headers["set-cookie"]
        assert c.get("/api/me").is_success
        auth.initialize()  # A restart with the same verifier keeps the session.
        assert c.get("/api/me").is_success
        original = Path(auth.verifier).read_bytes()
        Path(auth.verifier).write_bytes(os.urandom(80))
        auth.initialize()
        assert c.get("/api/me").status_code == 401
        Path(auth.verifier).write_bytes(original)
        auth.initialize()
        assert c.get("/api/me").status_code == 401
        assert sign_in().is_success
        conn.execute("UPDATE sessions SET expires=now()-interval '1 second'")
        assert c.get("/api/me").status_code == 401
        for _ in range(auth.ATTEMPTS):
            assert sign_in("wrong").status_code == 401
        assert sign_in().status_code == 429
        assert sign_in("wrong", "someone-else").status_code == 401
        conn.execute("UPDATE attempts SET at=now()-interval '2 minutes'")
        assert sign_in().is_success
print("Isolated HTTPS cookies, rotation, expiry, cooldown and recovery passed")
