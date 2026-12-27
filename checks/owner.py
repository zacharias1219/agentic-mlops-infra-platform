"""Test HTTPS cookies, expiry, rotation, throttling and password resets in a temporary database."""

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

        # Invited people can change their password, and recover from forgetting it.
        first, second, third = ["password number " + n for n in ("one", "two", "three")]
        auth.enroll(conn, "bea", first)
        auth.enroll(conn, "cy", first)

        def person(word, name="bea"):
            other = TestClient(app, base_url=auth.origin)
            reply = other.post("/api/login", json={"name": name, "password": word})
            return other if reply.is_success else None

        def change(client, current, new):
            body = {"current": current, "password": new}
            return client.post("/api/password", json=body).status_code

        assert change(TestClient(app, base_url=auth.origin), first, second) == 401
        bea, elsewhere, cy = person(first), person(first), person(first, "cy")
        assert change(bea, "wrong", second) == 403
        assert change(bea, first, "short") == 422
        assert change(bea, first, second) == 200
        assert bea.get("/api/me").is_success  # This device stays signed in.
        assert elsewhere.get("/api/me").status_code == 401
        assert cy.get("/api/me").is_success
        assert not person(first) and person(second)
        assert change(c, password, second) == 409  # The owner's is set in .env.

        def offer(client, name):
            return client.post("/api/resets", json={"name": name})

        def use(token, word):
            return c.post("/api/reset", json={"token": token, "password": word}).status_code

        assert offer(TestClient(app, base_url=auth.origin), "cy").status_code == 401
        assert offer(bea, "cy").status_code == offer(bea, "bea").status_code == 403
        assert offer(c, "owner").status_code == 409
        assert offer(c, "nobody").status_code == offer(c, None).status_code == 404
        older = offer(c, "bea").json()["token"]
        token = offer(c, "bea").json()["token"]
        assert use(older, third) == use("guess", third) == use(None, third) == 404
        assert bea.get("/api/me").is_success  # Nothing changes until the link is used.
        for _ in range(auth.ATTEMPTS):
            assert not person("wrong")
        assert use(token, "short") == 422
        assert use(token, third) == 200
        assert use(token, first) == 404
        assert bea.get("/api/me").status_code == 401 and cy.get("/api/me").is_success
        assert person(third) and not person(second)  # The lockout ended as well.
        token = offer(c, "bea").json()["token"]
        conn.execute("UPDATE resets SET expires=now()-interval '1 second'")
        assert use(token, first) == 404
print("Isolated HTTPS cookies, rotation, expiry, cooldown, password change and reset passed")
