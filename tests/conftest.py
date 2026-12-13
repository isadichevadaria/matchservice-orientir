"""Общие фикстуры: тестовая база PostgreSQL и запущенный экземпляр сервиса."""
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
TEST_DB_URL = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/matching_test")
os.environ["DATABASE_URL"] = TEST_DB_URL
# Интеграционные тесты не отправляют настоящие письма через локальный .env.
os.environ["SMTP_HOST"] = ""
sys.path.insert(0, str(ROOT))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def qualification_upload_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("qualification-documents")


@pytest.fixture(scope="session")
def base_url(qualification_upload_dir):
    from db.seed import seed
    seed(upload_dir=qualification_upload_dir)
    port = _free_port()
    env = dict(os.environ, DATABASE_URL=TEST_DB_URL, NOTIFY_LOG=str(ROOT / "tests" / "notifications_test.log"),
               QUALIFICATION_UPLOAD_DIR=str(qualification_upload_dir))
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            if requests.get(url + "/api/health", timeout=1).ok:
                break
        except requests.ConnectionError:
            time.sleep(0.2)
    yield url
    proc.terminate()
    proc.wait(timeout=10)


class Client:
    def __init__(self, base, token=None, credentials=None):
        self.base, self.token, self.credentials = base, token, credentials

    def _h(self):
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def get(self, path):
        return requests.get(self.base + path, headers=self._h(), timeout=10)

    def post(self, path, json=None):
        return requests.post(self.base + path, json=json or {}, headers=self._h(), timeout=10)

    def put(self, path, json=None):
        return requests.put(self.base + path, json=json or {}, headers=self._h(), timeout=10)


@pytest.fixture
def anon(base_url):
    return Client(base_url)


def login(base_url, email, password):
    r = requests.post(base_url + "/api/auth/login", json={"email": email, "password": password}, timeout=10)
    assert r.status_code == 200, r.text
    return Client(base_url, r.json()["token"], (email, password))


_counter = [0]


@pytest.fixture
def new_client(base_url):
    def make():
        _counter[0] += 1
        email = f"client{_counter[0]}_{time.time_ns()}@test.ru"
        r = requests.post(base_url + "/api/auth/register", json={
            "email": email, "password": "secret123",
            "full_name": f"Тестовый клиент {_counter[0]}", "role": "client", "consent": True}, timeout=10)
        assert r.status_code == 201, r.text
        return Client(base_url, r.json()["token"], (email, "secret123"))
    return make


@pytest.fixture
def directions(anon):
    def by_name(stype):
        return {d["name"]: d["id"] for d in anon.get(f"/api/directions?specialist_type={stype}").json()}
    return by_name
