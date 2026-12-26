"""AI plan changes must finish and be kept when the phone's connection drops."""
import os
import sys
import threading
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import main
import routers.plans as plans
from database import Base, get_db
from models.models import PlannedWorkout, TrainingPlan, User
from schemas import ClaudePlanResponse, PlanChatRequest
from services import jobs
from services.auth import get_current_user

ORIGIN = {"Origin": "http://localhost:3000"}


def _weeks(label):
    return {"summary": label, "total_weeks": 1, "weeks": [{"week_number": 1, "theme": label, "total_km": 5, "workouts": [
        {"day_of_week": "Saturday", "type": "easy", "description": label, "distance_km": 5}]}]}


@pytest.fixture()
def ctx(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    user = User(username="u", hashed_password="x")
    db.add(user); db.flush()
    plan = TrainingPlan(user_id=user.id, plan_type="general", plan_duration_weeks=1, schedule_description="",
                        injuries="", additional_notes="", plan_data=_weeks("old"))
    db.add(plan); db.flush()
    db.add(PlannedWorkout(plan_id=plan.id, week_number=1, day_of_week="Saturday", scheduled_date=date.today(),
                          workout_type="easy", description="old"))
    db.commit()
    monkeypatch.setattr(plans, "SessionLocal", Session)
    monkeypatch.setattr(jobs, "_jobs", {})
    main.app.dependency_overrides[get_db] = lambda: db
    main.app.dependency_overrides[get_current_user] = lambda: user
    yield db, user, plan, TestClient(main.app, raise_server_exceptions=False)
    main.app.dependency_overrides.clear()
    db.close()


def _revise(monkeypatch, gate=None):
    def fake(*a, **k):
        if gate:
            assert gate.wait(5)
        return {"type": "plan", "message": "Done", "plan": ClaudePlanResponse.model_validate(_weeks("new"))}
    monkeypatch.setattr(plans, "chat_plan_revision", fake)


def _only_job():
    (job,) = jobs._jobs.values()
    return job


def test_the_change_is_saved_and_kept_after_the_phone_disconnects(ctx, monkeypatch):
    db, user, plan, client = ctx
    gate = threading.Event()
    _revise(monkeypatch, gate)

    response = plans.chat_adjust(plan.id, PlanChatRequest(message="x"), db, user)
    assert response.status_code == 200  # the page never reads the body: it has gone away
    job = _only_job()
    path = f"/plans/{plan.id}/jobs/{job.id}"
    assert client.get(path).json() == {"done": False, "event": None}

    gate.set()
    assert job.done.wait(5)
    body = client.get(path).json()
    assert body["done"] and body["event"]["type"] == "plan"
    db.expire_all()
    assert db.get(TrainingPlan, plan.id).plan_data["summary"] == "new"


def test_a_connected_page_gets_the_job_id_then_the_result(ctx, monkeypatch):
    _, _, plan, client = ctx
    _revise(monkeypatch)
    text = client.post(f"/plans/{plan.id}/chat", json={"message": "x"}).text
    assert text.index('"type": "job"') < text.index('"type": "status"') < text.index('"type": "plan"')


def test_a_second_change_waits_for_the_first(ctx, monkeypatch):
    db, user, plan, client = ctx
    gate = threading.Event()
    _revise(monkeypatch, gate)
    plans.chat_adjust(plan.id, PlanChatRequest(message="x"), db, user)
    first = _only_job()
    assert client.post(f"/plans/{plan.id}/chat", json={"message": "x"}).status_code == 409
    gate.set()
    assert first.done.wait(5)
    assert client.post(f"/plans/{plan.id}/chat", json={"message": "x"}).status_code == 200


def test_results_are_private_and_unknown_jobs_are_reported(ctx):
    _, user, plan, client = ctx
    job = jobs.start("adjust", plan.id, user.id + 1, lambda: {"type": "question", "message": "secret"})
    assert client.get(f"/plans/{plan.id}/jobs/{job.id}").status_code == 404
    assert client.get(f"/plans/{plan.id}/jobs/nope").status_code == 404


def test_ai_failures_become_error_events(ctx, monkeypatch):
    _, _, plan, client = ctx

    def fail(*a, **k):
        raise RuntimeError("AI is down")
    monkeypatch.setattr(plans, "assess_plan_chat", fail)
    text = client.post(f"/plans/{plan.id}/assess/start", json={}).text
    assert '"type": "error", "message": "AI is down"' in text


def test_a_quiet_job_keeps_the_connection_warm(monkeypatch):
    monkeypatch.setattr(jobs, "_KEEPALIVE_SECONDS", 0.01)
    gate = threading.Event()
    events = jobs.stream(jobs.start("adjust", 1, 1, lambda: gate.wait(5) and {"type": "question", "message": "hi"}), "Thinking…")
    assert ["job" in next(events), "status" in next(events), next(events)] == [True, True, ": keepalive\n\n"]
    gate.set()
    assert '"hi"' in list(events)[-1]


def test_a_server_error_can_be_read_by_the_page(ctx, monkeypatch):
    _, _, plan, client = ctx

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(plans, "_plan_calendar", boom)
    r = client.post(f"/plans/{plan.id}/chat", json={"message": "x"}, headers=ORIGIN)
    assert r.status_code == 500 and r.headers["access-control-allow-origin"] == ORIGIN["Origin"]
    r = client.post(f"/plans/{plan.id}/chat", json={"message": "x"}, headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_logs_tell_the_story_of_a_dropped_connection(ctx, monkeypatch, caplog):
    caplog.set_level("INFO", logger="services.jobs")
    db, user, plan, client = ctx
    gate = threading.Event()
    job = jobs.start("adjust", plan.id, user.id, lambda: gate.wait(5) and {"type": "question", "message": "private words"})
    page = jobs.stream(job, "Thinking…")
    next(page)
    page.close()  # what the server does when the phone goes away
    gate.set()
    assert job.done.wait(5)
    client.get(f"/plans/{plan.id}/jobs/{job.id}")

    stages = ["started", "disconnected", "finished with 'question'", "picked up"]
    logged = [r.getMessage() for r in caplog.records]
    assert [any(s in m for m in logged) for s in stages] == [True] * 4
    assert "private words" not in " ".join(logged)
