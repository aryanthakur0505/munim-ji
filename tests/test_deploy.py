"""Deployment features: shop PIN, health check, database location, demo data."""
import pytest
from fastapi.testclient import TestClient

import app.auth as auth
import app.main as main
from app.ledger import Ledger, connect, default_db_path, seed_demo


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(main, "ledger", Ledger(connect(":memory:")))
    auth._failures.clear()
    yield TestClient(main.app)
    auth._failures.clear()


def test_no_pin_means_open_like_before(client, monkeypatch):
    monkeypatch.delenv("SHOP_PIN", raising=False)
    assert client.get("/api/ledger").status_code == 200
    assert client.get("/", follow_redirects=False).status_code == 200


def test_pin_blocks_pages_and_api_until_login(client, monkeypatch):
    monkeypatch.setenv("SHOP_PIN", "482913")
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert client.get("/api/ledger").status_code == 401
    assert client.get("/static/app.js", follow_redirects=False).status_code == 303
    assert client.get("/health").status_code == 200          # host's check needs no PIN
    assert "PIN" in client.get("/login").text


def test_wrong_pin_rejected_right_pin_logs_in(client, monkeypatch):
    monkeypatch.setenv("SHOP_PIN", "482913")
    r = client.post("/login", data={"pin": "000000"}, follow_redirects=False)
    assert r.status_code == 401 and auth.COOKIE not in r.cookies
    r = client.post("/login", data={"pin": "482913"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "482913" not in r.headers["set-cookie"]           # the cookie never holds the PIN
    assert client.get("/api/ledger").status_code == 200      # cookie kept by the client


def test_changing_pin_logs_everyone_out(client, monkeypatch):
    monkeypatch.setenv("SHOP_PIN", "482913")
    client.post("/login", data={"pin": "482913"})
    monkeypatch.setenv("SHOP_PIN", "771205")
    assert client.get("/api/ledger").status_code == 401


def test_guessing_is_stopped(client, monkeypatch):
    monkeypatch.setenv("SHOP_PIN", "482913")
    for i in range(auth.MAX_FAILURES):
        assert client.post("/login", data={"pin": f"{i:06d}"}).status_code == 401
    # even the right PIN waits now, so guessing can't continue
    assert client.post("/login", data={"pin": "482913"}).status_code == 429


def test_faked_addresses_hit_the_overall_limit(client, monkeypatch):
    monkeypatch.setenv("SHOP_PIN", "482913")
    for i in range(auth.MAX_FAILURES_ALL):
        client.post("/login", data={"pin": "1"}, headers={"x-forwarded-for": f"10.0.0.{i}"})
    r = client.post("/login", data={"pin": "482913"}, headers={"x-forwarded-for": "10.9.9.9"})
    assert r.status_code == 429


def test_db_path_setting(tmp_path, monkeypatch):
    target = tmp_path / "disk" / "khata.db"
    monkeypatch.setenv("KIRANA_DB_PATH", str(target))
    assert default_db_path() == target and target.parent.is_dir()
    monkeypatch.delenv("KIRANA_DB_PATH")
    assert default_db_path().name == "kirana.db"


def test_cookie_key_is_random_and_kept_when_no_secret_is_set(tmp_path, monkeypatch):
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.setenv("KIRANA_DB_PATH", str(tmp_path / "data" / "kirana.db"))
    first = auth._token("482913")
    assert (tmp_path / "data" / ".session_secret").exists()  # saved next to the khata
    assert auth._token("482913") == first                    # same key after a restart
    monkeypatch.setenv("KIRANA_DB_PATH", str(tmp_path / "other" / "kirana.db"))
    assert auth._token("482913") != first                    # a different server: different key


def test_railway_volume_is_used_for_the_khata(tmp_path, monkeypatch):
    monkeypatch.delenv("KIRANA_DB_PATH", raising=False)
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path / "data"))
    assert default_db_path() == tmp_path / "data" / "kirana.db"


def test_hosted_detection(monkeypatch):
    for k in ("RENDER", "RAILWAY_PROJECT_ID", "RAILWAY_ENVIRONMENT_NAME"):
        monkeypatch.delenv(k, raising=False)
    assert not auth.hosted()                                 # laptop
    monkeypatch.setenv("RAILWAY_PROJECT_ID", "p-123")
    assert auth.hosted()                                     # Railway


def test_root_main_exposes_the_app():
    import main as root_main                                 # what `uvicorn main:app` loads
    assert root_main.app is main.app


def test_demo_data_only_fills_an_empty_khata():
    lg = Ledger(connect(":memory:"))
    assert seed_demo(lg) is True
    assert {d["name"]: d["balance"] for d in lg.dues()} == \
        {"Sharma ji": 320, "Raju bhaiya": 150, "Sharma aunty": 90}
    lg.add_entry("Raju bhaiya", "credit", 10, "", said="")
    assert seed_demo(lg) is False                            # never touches real data
    assert lg.balance("Raju bhaiya") == 160
