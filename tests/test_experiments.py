import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import experiments


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("AGENTOS_DEMO", "1")
    app = FastAPI()
    app.include_router(experiments.router, prefix="/api")
    with TestClient(app) as client:
        yield client


def upload(client, data, headers=None):
    return client.post("/api/experiments/analyze", headers=headers, files={"file": ("data.csv", data)})


AUTH = {"Authorization": "Bearer dev-alice"}


def test_analyze_scoped_csv(client):
    table = '\ufeff批次,温度\r\n"上海,甲",4\r\n乙,10\r\n丙,\r\n丁,未测\r\n'
    assert upload(client, table).status_code == 401
    assert upload(client, table, AUTH | {"X-Workspace-ID": "other"}).status_code == 403
    response = upload(client, table, AUTH)
    assert response.status_code == 200
    data = response.json()
    assert data["row_count"] == 4
    label, temp = data["columns"]
    assert label["text_count"] == 4 and label["mean"] is None
    assert temp == {
        "name": "温度", "numeric_count": 2, "missing_count": 1, "text_count": 1,
        "minimum": 4, "mean": 7, "maximum": 10,
    }


@pytest.mark.parametrize("data", [
    "", "a\n", "a, a\n1,2", "a,\n1,2", "a,b\n1", 'a\n"1', "a\nNaN", "a\n1e999",
    b"a\n\xff", "a\n\x00", "h\n" + "0\n" * (experiments.MAX_ROWS + 1),
])
def test_invalid_csv(client, data):
    assert upload(client, data, AUTH).status_code == 422


def test_large_input(client):
    assert upload(client, b"a" * (experiments.MAX_BYTES + 1), AUTH).status_code == 413


def test_mean_of_large_values_stays_finite(client):
    assert upload(client, "x\n1e308\n1e308", AUTH).json()["columns"][0]["mean"] == 1e308
