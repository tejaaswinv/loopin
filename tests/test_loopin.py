from fastapi.testclient import TestClient

from backend.app.main import app


client = TestClient(app)


def test_create_room_and_post_message():
    created = client.post("/api/rooms", json={"name": "Test Room"})
    assert created.status_code == 200
    room = created.json()
    assert room["room_code"]

    posted = client.post(
        f"/api/rooms/{room['room_code']}/messages",
        json={"sender_name": "Tester", "source_platform": "web", "content": "hello"},
    )
    assert posted.status_code == 200
    assert posted.json()["content"] == "hello"

    messages = client.get(f"/api/rooms/{room['room_code']}/messages").json()
    assert len(messages) >= 1
    assert messages[-1]["sender_name"] == "Tester"


def test_openai_status_and_local_fallback_ai_command():
    created = client.post("/api/rooms", json={"name": "AI Room"}).json()
    code = created["room_code"]
    client.post(
        f"/api/rooms/{code}/messages",
        json={"sender_name": "Tester", "source_platform": "web", "content": "We need to finish the pitch deck by 5pm."},
    )

    status = client.get("/openai/status")
    assert status.status_code == 200
    assert "commands" in status.json()

    ai = client.post(f"/api/bridges/{code}/ai/summarize", json={})
    assert ai.status_code == 200
    assert ai.json()["message"]["source_platform"] == "openai"
    assert "OPENAI_API_KEY" in ai.json()["message"]["content"] or "Summary" in ai.json()["message"]["content"]


def test_authorized_handle_and_group_connection_protocol():
    user = client.post("/api/users", json={"display_name": "Teja"})
    assert user.status_code == 200
    user_id = user.json()["user_id"]

    bridge = client.post("/api/bridges", json={"name": "Native Group Bridge", "owner_user_id": user_id})
    assert bridge.status_code == 200
    bridge_code = bridge.json()["room_code"]

    handle = client.post(
        f"/api/users/{user_id}/handles",
        json={"platform": "telegram", "handle_label": "@teja"},
    )
    assert handle.status_code == 200
    handle_id = handle.json()["handle_id"]

    connection = client.post(
        f"/api/bridges/{bridge_code}/connect-group",
        json={
            "platform": "whatsapp",
            "group_label": "Hackathon WhatsApp Group",
            "invite_link": "https://chat.whatsapp.com/example",
            "via_handle_id": handle_id,
        },
    )
    assert connection.status_code == 200
    assert connection.json()["platform"] == "whatsapp"
    assert "official" in connection.json()["compliance_note"].lower()

    relayed = client.post(
        "/api/protocol/relay",
        json={
            "bridge_code": bridge_code,
            "source_platform": "telegram",
            "source_group_id": "telegram-group-1",
            "source_user_handle": handle_id,
            "sender_name": "Teja",
            "content": "hello from telegram",
        },
    )
    assert relayed.status_code == 200
    assert relayed.json()["content"] == "hello from telegram"
