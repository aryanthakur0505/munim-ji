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


def test_demo_data_only_fills_an_empty_khata():
    lg = Ledger(connect(":memory:"))
    assert seed_demo(lg) is True
    assert {d["name"]: d["balance"] for d in lg.dues()} == \
        {"Sharma ji": 320, "Raju bhaiya": 150, "Sharma aunty": 90}
    lg.add_entry("Raju bhaiya", "credit", 10, "", said="")
    assert seed_demo(lg) is False                            # never touches real data
    assert lg.balance("Raju bhaiya") == 160
