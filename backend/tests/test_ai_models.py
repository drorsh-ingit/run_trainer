"""Model selection and how requests to Claude are built (no network)."""
import os
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import services.claude as claude
from schemas import AssessStartRequest, PlanChatRequest, PlanOut, PreviewChatRequest
from services.ai_models import ALLOWED_MODELS, DEFAULT_MODEL, _SUCCESSORS, current_model


def test_retired_models_map_to_ones_we_offer():
    assert current_model("claude-opus-5") == "claude-opus-5-5"
    assert current_model("claude-sonnet-4-6") == "claude-sonnet-5-5"
    assert set(_SUCCESSORS.values()) <= ALLOWED_MODELS
    assert not set(_SUCCESSORS) & ALLOWED_MODELS


def test_other_models_are_kept_and_unset_means_default():
    assert all(current_model(m) == m for m in ALLOWED_MODELS)
    assert current_model(None) == DEFAULT_MODEL in ALLOWED_MODELS


def test_requests_and_saved_plans_naming_a_retired_model_are_upgraded():
    assert PlanChatRequest(message="x", ai_model="claude-opus-5").ai_model == "claude-opus-5-5"
    assert AssessStartRequest().ai_model is None  # falls back to the plan's own model
    assert PreviewChatRequest(current_plan={}, message="x", schedule_description="").ai_model == DEFAULT_MODEL
    plan = PlanOut(id=1, goal_distance=None, goal_date=None, schedule_description="", injuries="",
                   additional_notes="", plan_data={}, workouts=[], ai_model="claude-sonnet-4-6")
    assert plan.ai_model == "claude-sonnet-5-5"


@pytest.fixture()
def fake_api(monkeypatch):
    """Captures the request and returns whatever response the test sets."""
    api = SimpleNamespace(request=None, response=SimpleNamespace(
        stop_reason="end_turn", stop_details=None, usage=SimpleNamespace(input_tokens=1, output_tokens=2), content=[SimpleNamespace(type="text", text="hi")]))

    @contextmanager
    def stream(**kwargs):
        api.request = kwargs
        yield SimpleNamespace(get_final_message=lambda: api.response)

    monkeypatch.setattr(claude, "_get_client", lambda: SimpleNamespace(messages=SimpleNamespace(stream=stream)))
    return api


def test_small_replies_still_leave_room_for_thinking(fake_api):
    assert claude._call_model("claude-opus-5-5", "s", [], 500) == "hi"
    assert fake_api.request["max_tokens"] == 500 + claude._THINKING_HEADROOM
    assert "output_config" not in fake_api.request  # the model's default effort


def test_effort_can_be_lowered_for_simple_jobs(fake_api):
    claude._call_model(DEFAULT_MODEL, "s", [], 500, effort="low")
    assert fake_api.request["output_config"] == {"effort": "low"}


@pytest.mark.parametrize("reason, message", [("max_tokens", "too long"), ("refusal", "declined")])
def test_unusable_responses_raise_a_clear_error(fake_api, reason, message):
    fake_api.response.stop_reason = reason
    with pytest.raises(claude.AIServiceError, match=message):
        claude._call_model(DEFAULT_MODEL, "s", [], 500)
