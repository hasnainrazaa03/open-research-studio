"""Access protection (app/access.py, routers/auth.py) and language-model limits (services/llm/limits.py)."""
from __future__ import annotations

import dataclasses
import logging
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import access
from app.config import settings
from app.main import app
from app.ratelimit import SlidingWindow
from app.routers import auth
from app.services.llm import ProviderError
from app.services.llm.limits import LimitedProvider, ModelBudget

LOCAL = ("127.0.0.1", 50001)
REMOTE = ("203.0.113.5", 40000)


def client_from(addr=LOCAL, base="http://127.0.0.1") -> TestClient:
    return TestClient(app, base_url=base, client=addr, follow_redirects=False)


@pytest.fixture
def mode(monkeypatch, tmp_path, client):  # client: the app has started (database ready)
    """Switch the access settings for one test: mode(password=..., host=..., ...)."""
    def set_(**changes):
        monkeypatch.setattr(access, "settings", dataclasses.replace(settings, data_dir=tmp_path, **changes))
        monkeypatch.setattr(auth, "settings", dataclasses.replace(settings, data_dir=tmp_path, **changes))
        access.reset_config()
        return access.config()
    monkeypatch.setattr(auth, "FAILED_PER_CLIENT", SlidingWindow(5, 900))
    monkeypatch.setattr(auth, "FAILED_IN_ALL", SlidingWindow(30, 900))
    yield set_
    access.reset_config()


# --- local mode (make dev / make run) --------------------------------------------------------------------------------

def test_local_mode_answers_this_computer_only(mode):
    assert mode().mode == "local"
    assert client_from().get("/api/workspace").status_code == 200
    r = client_from(REMOTE).get("/api/workspace")
    assert r.status_code == 403 and r.json()["error"]["code"] == "local_only" and "ORS_PASSWORD" in r.json()["error"]["hint"]
    page = client_from(REMOTE).get("/", headers={"accept": "text/html"})
    assert page.status_code == 403 and page.headers["content-type"].startswith("text/html")
    # Through a proxy on this computer: the real client may be anywhere.
    r = client_from().get("/api/workspace", headers={"x-forwarded-for": "198.51.100.7"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "local_only"


def test_local_mode_refuses_other_host_names(mode):
    # A web page can point its own domain at 127.0.0.1 (DNS rebinding); the Host header still names that domain.
    mode()
    r = client_from(base="http://evil.example").get("/api/workspace")
    assert r.status_code == 403 and r.json()["error"]["code"] == "host_not_allowed"
    for host in ("localhost:8000", "127.0.0.1:5173", "[::1]:8000"):
        assert client_from().get("/api/workspace", headers={"host": host}).status_code == 200, host
    mode(allowed_hosts=("studio.lan",))
    assert client_from(base="http://studio.lan:8000").get("/api/workspace").status_code == 200


def test_changes_requested_by_other_websites_are_refused(mode):
    mode()
    c = client_from()
    before = len(c.get("/api/projects").json())
    for headers in ({"origin": "http://evil.example"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}):
        r = c.post("/api/projects", json={"kind": "dataset", "title": "Forged"}, headers=headers)
        assert r.status_code == 403 and r.json()["error"]["code"] == "cross_site", headers
    assert len(c.get("/api/projects").json()) == before
    assert c.get("/api/projects", headers={"origin": "http://evil.example"}).status_code == 200  # reading is fine
    ok = c.post("/api/projects", json={"kind": "dataset", "title": "Same site"}, headers={"origin": "http://127.0.0.1"})
    assert ok.status_code in (200, 201)
    dev = c.post("/api/projects", json={"kind": "dataset", "title": "Dev server"},
                 headers={"origin": "http://127.0.0.1:5173", "sec-fetch-site": "same-site"})
    assert dev.status_code in (200, 201)  # the Vite dev server, listed in ORS_CORS_ORIGINS
    for p in (ok.json(), dev.json()):
        c.delete(f"/api/projects/{p['id']}")


# --- password mode ---------------------------------------------------------------------------------------------------

def test_password_mode_requires_signing_in(mode):
    cfg = mode(password="correct horse battery")
    assert cfg.mode == "password" and cfg.password_source == "env"
    c = client_from(REMOTE)
    r = c.get("/api/workspace")
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth_required"
    page = c.get("/projects?kind=paper", headers={"accept": "text/html"})
    assert page.status_code == 303 and page.headers["location"] == "/login?next=/projects%3Fkind%3Dpaper"
    assert c.get("/api/health/live").status_code == 200
    assert c.get("/api/auth/status").json() == {"mode": "password", "signed_in": False, "user": None,
                                                "password_source": "env", "session_days": settings.session_days}
    login = c.get("/login?next=/projects")
    assert login.status_code == 200 and 'name="password"' not in login.text and "name=password" in login.text
    assert "correct horse" not in login.text
    # A loopback address is no exemption: a reverse proxy on this machine would otherwise open the app to everyone.
    assert client_from().get("/api/workspace").status_code == 401


def test_signing_in_and_out(mode):
    mode(password="correct horse battery")
    c = client_from(REMOTE)
    wrong = c.post("/api/auth/login", data={"password": "nope", "next": "/projects"})
    # Back to the sign-in page by redirect, so Back and Reload never resubmit the password.
    assert wrong.status_code == 303 and wrong.headers["location"] == "/login?next=/projects&error=wrong"
    again = c.get(wrong.headers["location"])
    assert "not right" in again.text and "aria-invalid" in again.text
    r = c.post("/api/auth/login", data={"password": "correct horse battery", "next": "/projects?kind=paper"})
    assert r.status_code == 303 and r.headers["location"] == "/projects?kind=paper"
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith(access.cookie_name() + "=") and "httponly" in cookie and "samesite=strict" in cookie
    assert "secure" not in cookie  # plain http here; see the proxy test for https
    assert c.get("/api/workspace").status_code == 200
    assert c.get("/api/auth/status").json()["signed_in"] is True
    assert c.get("/login").status_code == 303  # already signed in
    out = c.post("/api/auth/logout", data={})
    assert out.status_code == 303 and access.cookie_name() in out.headers["set-cookie"] and "max-age=0" in out.headers["set-cookie"].lower()
    assert c.get("/api/workspace").status_code == 401


def test_sign_in_only_returns_to_this_site(mode):
    mode(password="pw-123456")
    for target in ("//evil.example/x", "https://evil.example/", "/\\evil.example", "javascript:alert(1)"):
        r = client_from(REMOTE).post("/api/auth/login", data={"password": "pw-123456", "next": target})
        assert r.status_code == 303 and r.headers["location"] == "/", target


def test_sessions_cannot_be_forged_and_end(mode):
    mode(password="first-password")
    c = client_from(REMOTE)
    good = access.new_session()
    name = access.cookie_name()
    c.cookies.set(access.cookie_name(), good)
    assert c.get("/api/workspace").status_code == 200
    issued, expires, nonce, mac = good.split(".")
    for forged in (f"{issued}.{int(expires) + 999999}.{nonce}.{mac}", f"{issued}.{expires}.{nonce}.{'0' * 64}", "x"):
        c.cookies.set(access.cookie_name(), forged)
        assert c.get("/api/workspace").status_code == 401, forged
    body = f"{int(time.time()) - 100}.{int(time.time()) - 1}.abc"
    c.cookies.set(access.cookie_name(), f"{body}.{access._mac(access.config(), body)}")
    assert c.get("/api/workspace").status_code == 401  # expired
    # Changing the password signs everyone out.
    c.cookies.set(access.cookie_name(), good)
    mode(password="second-password")
    assert c.get("/api/workspace").status_code == 401


def test_password_guessing_is_stopped(mode):
    mode(password="right-password")
    c = client_from(REMOTE)
    for _ in range(5):
        assert c.post("/api/auth/login", json={"password": "guess"}).status_code == 401
    r = c.post("/api/auth/login", json={"password": "right-password"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0  # even the right one, while locked out
    page = c.post("/api/auth/login", data={"password": "right-password", "next": "/"})
    assert page.status_code == 303 and "error=locked" in page.headers["location"]
    assert "Too many wrong passwords" in c.get(page.headers["location"]).text
    other = client_from(("198.51.100.20", 1))
    assert other.post("/api/auth/login", json={"password": "right-password"}).status_code == 200


def test_login_from_another_website_is_refused(mode):
    mode(password="right-password")
    r = client_from(REMOTE).post("/api/auth/login", data={"password": "right-password"},
                                 headers={"origin": "http://evil.example"})
    assert r.status_code == 403 and "set-cookie" not in r.headers


def test_a_server_listening_beyond_this_computer_generates_a_password(mode, caplog):
    caplog.set_level(logging.INFO)
    cfg = mode(host="0.0.0.0")
    assert cfg.mode == "password" and cfg.password_source == "generated"
    secret_file = cfg.generated_file
    password = secret_file.read_text().strip()
    assert len(password) >= 16 and oct(secret_file.stat().st_mode & 0o777) == "0o600"
    assert password not in caplog.text and str(secret_file) in caplog.text  # where it is, never what it is
    assert oct((secret_file.parent / ".secret-key").stat().st_mode & 0o777) == "0o600"
    c = client_from(REMOTE)
    assert c.post("/api/auth/login", json={"password": password}).status_code == 200
    assert c.get("/api/workspace").status_code == 200
    assert "docker compose exec -u ors app cat /data/.access-password" in client_from(("198.51.100.30", 2)).get("/login").text
    assert mode(host="0.0.0.0").password_source == "generated" and secret_file.read_text().strip() == password


def test_password_from_a_file(mode, tmp_path):
    f = tmp_path / "pw.txt"
    f.write_text("from-a-secrets-file\n")
    assert mode(password_file=str(f)).password_source == "file"
    assert client_from(REMOTE).post("/api/auth/login", json={"password": "from-a-secrets-file"}).status_code == 200
    with pytest.raises(RuntimeError, match="cannot be read"):
        mode(password_file=str(tmp_path / "missing.txt"))


# --- proxy mode and forwarded headers --------------------------------------------------------------------------------

def test_proxy_mode_believes_only_the_trusted_proxy(mode):
    mode(auth_proxy_header="X-Forwarded-User", trusted_proxies="10.0.0.2")
    proxy = client_from(("10.0.0.2", 3000))
    r = proxy.get("/api/workspace", headers={"x-forwarded-user": "ada", "x-forwarded-for": "198.51.100.40"})
    assert r.status_code == 200
    st = proxy.get("/api/auth/status", headers={"x-forwarded-user": "ada"}).json()
    assert st["mode"] == "proxy" and st["user"] == "ada" and st["signed_in"] is True
    assert proxy.get("/api/workspace").status_code == 401  # the proxy did not name anyone
    direct = client_from(REMOTE).get("/api/workspace", headers={"x-forwarded-user": "ada"})
    assert direct.status_code == 401  # anyone can send the header; only the proxy is believed


def test_https_behind_a_trusted_proxy_gets_a_secure_cookie(mode):
    mode(password="right-password", trusted_proxies="10.0.0.2")
    proxy = client_from(("10.0.0.2", 3000))
    r = proxy.post("/api/auth/login", json={"password": "right-password"},
                   headers={"x-forwarded-proto": "https", "x-forwarded-for": "198.51.100.50"})
    assert r.status_code == 200 and "secure" in r.headers["set-cookie"].lower()
    spoofed = client_from(REMOTE).post("/api/auth/login", json={"password": "right-password"},
                                       headers={"x-forwarded-proto": "https"})
    assert "secure" not in spoofed.headers["set-cookie"].lower()  # not from a proxy: the header is ignored


def test_changes_through_a_proxy_that_rewrites_host_are_not_mistaken_for_another_site(mode):
    # nginx's default sends Host: <upstream address>; the browser's Origin names the public site.
    mode(password="right-password", trusted_proxies="10.0.0.2")
    headers = {"host": "127.0.0.1:8000", "x-forwarded-host": "studio.example.org", "x-forwarded-proto": "https",
               "origin": "https://studio.example.org"}
    proxy = client_from(("10.0.0.2", 3000))
    assert proxy.post("/api/auth/login", json={"password": "right-password"}, headers=headers).status_code == 200
    spoof = client_from(REMOTE).post("/api/auth/login", json={"password": "right-password"},
                                     headers=headers | {"x-forwarded-proto": "http"})
    assert spoof.status_code == 403  # X-Forwarded-Host only counts from the proxy


def test_the_forwarded_client_is_the_last_untrusted_address():
    cfg = access.AccessConfig(mode="local", proxies=access._networks("10.0.0.0/8, 127.0.0.1"))
    assert access._forwarded_client(cfg, "1.2.3.4, 198.51.100.9, 10.0.0.5") == "198.51.100.9"
    assert access._forwarded_client(cfg, "not-an-ip") is None


# --- language-model limits -------------------------------------------------------------------------------------------

def test_model_calls_are_limited_per_person_installation_and_day():
    b = ModelBudget(per_minute=3, per_person_minute=2, per_day=4)
    b.take("ip:a")
    b.take("ip:a")
    with pytest.raises(ProviderError, match="2 calls a minute per person"):
        b.take("ip:a")
    b.take("ip:b")
    with pytest.raises(ProviderError, match="3 calls a minute for this installation"):
        b.take("ip:c")
    b.minute = SlidingWindow(10, 60)
    b.take("")  # background work counts toward the installation only
    with pytest.raises(ProviderError, match="4 calls a day"):
        b.take("ip:d")
    assert ModelBudget(0, 0, 0).take("ip:a") is None  # 0 = no limit


def test_a_call_over_the_limit_is_never_made(monkeypatch):
    from app.services.llm import limits

    calls = []

    class Fake:
        name, model = "anthropic", "claude-test"

        def complete_json(self, **kw):
            calls.append(kw)
            return {"ok": True}

    monkeypatch.setattr(limits, "budget", ModelBudget(per_minute=10, per_person_minute=1, per_day=100))
    p = LimitedProvider(Fake())
    token = access.current_client.set("session:abc")
    try:
        assert p.complete_json(system="s", user="u", schema={}) == {"ok": True}
        with pytest.raises(ProviderError, match="try again in"):
            p.complete_json(system="s", user="u", schema={})
    finally:
        access.current_client.reset(token)
    assert len(calls) == 1 and (p.name, p.model) == ("anthropic", "claude-test")


def test_the_real_provider_is_always_wrapped(monkeypatch):
    import sys
    import types

    from app.services import llm

    fake_module = types.ModuleType("app.services.llm.anthropic_provider")

    class AnthropicProvider:
        name, model = "anthropic", "claude-test"

    fake_module.AnthropicProvider = AnthropicProvider
    monkeypatch.setitem(sys.modules, "app.services.llm.anthropic_provider", fake_module)
    monkeypatch.setattr(llm, "settings", dataclasses.replace(settings, llm_provider="anthropic"))
    monkeypatch.setattr(llm, "_provider", None)
    monkeypatch.setattr(llm, "_error", None)
    assert isinstance(llm.get_provider(), LimitedProvider)
    assert llm.provider_info()["limits"] == {"per_minute": 20, "per_person_minute": 10, "per_day": 500}


def test_settings_files_are_private(tmp_path):
    made = access._private_file(tmp_path / "x", lambda: "value")
    assert made == "value" and oct((tmp_path / "x").stat().st_mode & 0o777) == "0o600"
    assert access._private_file(tmp_path / "x", lambda: "other") == "value"
    assert not Path(os.devnull).is_dir()


def test_parallel_guesses_cannot_slip_past_the_limit(mode):
    import concurrent.futures

    mode(password="right-password")
    checked = []
    real = access.check_password
    access_check = lambda pw: checked.append(pw) or real(pw)  # noqa: E731
    import app.access as acc
    orig = acc.check_password
    acc.check_password = access_check
    try:
        c = client_from(REMOTE)
        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            codes = list(pool.map(lambda _: c.post("/api/auth/login", json={"password": "guess"}).status_code, range(40)))
    finally:
        acc.check_password = orig
    assert len(checked) == 5 and codes.count(401) == 5 and codes.count(429) == 35


def test_many_wrong_passwords_slow_down_but_lock_nobody_else_out(mode, monkeypatch):
    mode(password="right-password")
    monkeypatch.setattr(auth, "THROTTLE_S", 0.01)
    for i in range(32):  # from many addresses: each stays under its own limit
        client_from((f"198.51.100.{i}", 1)).post("/api/auth/login", json={"password": "guess"})
    assert client_from(("192.0.2.200", 1)).post("/api/auth/login", json={"password": "right-password"}).status_code == 200


def test_an_oversized_sign_in_is_refused_unread(mode):
    mode(password="right-password")
    big = "x" * (auth.MAX_BODY + 1)
    r = client_from(REMOTE).post("/api/auth/login", content=f'{{"password": "{big}"}}',
                                 headers={"content-type": "application/json"})
    assert r.status_code == 413
    r = client_from(REMOTE).post("/api/auth/login", content="password=" + big,
                                 headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.status_code == 413


@pytest.mark.parametrize("header", [("forwarded", "for=198.51.100.7"), ("x-real-ip", "198.51.100.7"),
                                    ("via", "1.1 nginx"), ("x-forwarded-host", "studio.example.org")])
def test_local_mode_refuses_anything_that_came_through_a_proxy(mode, header):
    mode()
    r = client_from().get("/api/workspace", headers=[header])
    assert r.status_code == 403 and r.json()["error"]["code"] == "local_only"


def test_two_installations_on_one_machine_do_not_share_a_cookie(mode, tmp_path, monkeypatch):
    a = mode(password="pw-a-123456", secret_key="secret-of-a").cookie_name
    b = mode(password="pw-b-123456", secret_key="secret-of-b").cookie_name
    assert a != b and a.startswith("ors_session_") and b.startswith("ors_session_")


def test_a_refused_form_post_gets_a_page_that_names_the_likely_cause(mode):
    mode(password="right-password")
    r = client_from(REMOTE).post("/api/auth/login", data={"password": "x"},
                                 headers={"origin": "https://studio.example.org", "accept": "text/html"})
    assert r.status_code == 403 and r.headers["content-type"].startswith("text/html")
    assert "X-Forwarded-Host" in r.text and "ORS_TRUSTED_PROXIES" in r.text
