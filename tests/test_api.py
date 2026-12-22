from fastapi.testclient import TestClient

from app.main import create_app
from fakes import FakeLLM, call, say


def test_health_reports_model_state(tmp_path):
    client = TestClient(create_app(llm=FakeLLM([]), db_path=tmp_path / "a.db"))
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["model_loaded"] is True
    assert h["data"]["readings"] == 2688 and h["data"]["buildings"] == 4


def test_chat_returns_answer_and_tool_calls(tmp_path):
    llm = FakeLLM([call("get_building", building="GIFT-D1"), say("GIFT-D1 is a data centre run by Vikram Desai.")])
    client = TestClient(create_app(llm=llm, db_path=tmp_path / "a.db"))
    r = client.post("/chat", json={"session_id": "q1", "message": "What kind of building is GIFT-D1?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"].startswith("GIFT-D1 is a data centre")
    assert body["tool_calls"][0]["name"] == "get_building"
    assert body["tool_calls"][0]["arguments"] == {"building": "GIFT-D1"}


def test_chat_validates_input(tmp_path):
    client = TestClient(create_app(llm=FakeLLM([]), db_path=tmp_path / "a.db"))
    assert client.post("/chat", json={"message": "hi"}).status_code == 422


def test_work_orders_survive_restart(tmp_path):
    db = tmp_path / "a.db"
    llm = FakeLLM([call("create_work_order", building="GIFT-T2", sop_id="SOP-W01"), say("Raised WO-0001.")])
    client = TestClient(create_app(llm=llm, db_path=db))
    client.post("/chat", json={"session_id": "s", "message": "Raise a work order for the Tower 2 leak"})

    restarted = TestClient(create_app(llm=FakeLLM([]), db_path=db))
    wos = restarted.get("/work-orders").json()["work_orders"]
    assert len(wos) == 1 and wos[0]["team"] == "PLB-1" and wos[0]["priority"] == "P1"
