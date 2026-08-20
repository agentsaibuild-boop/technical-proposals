"""Offline tests for OpenRouter routing."""

from unittest.mock import MagicMock, patch

from src import anthropic_client, config


def test_openrouter_branch_formats_payload(monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(config, "OPENROUTER_MODEL", "test/model:free")

    fake = MagicMock()
    fake.status_code = 200
    fake.json.return_value = {
        "id": "req-1",
        "choices": [{"message": {"content": "отговор"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    with patch("httpx.post", return_value=fake) as post:
        out = anthropic_client.complete(
            system="системен промпт",
            messages=[{"role": "user", "content": "въпрос"}],
            max_tokens=100,
        )
    assert out == "отговор"
    payload = post.call_args.kwargs["json"]
    assert payload["model"] == "test/model:free"
    assert payload["messages"][0] == {"role": "system",
                                      "content": "системен промпт"}
    assert payload["messages"][1]["content"] == "въпрос"
    assert anthropic_client.last_meta["truncated"] is False
    assert anthropic_client.last_meta["model"] == "test/model:free"
    assert anthropic_client.last_meta["input_tokens"] == 10
    assert anthropic_client.last_meta["output_tokens"] == 5


def test_openrouter_truncation_flagged(monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")

    fake = MagicMock()
    fake.status_code = 200
    fake.json.return_value = {
        "choices": [{"message": {"content": "непълен"},
                     "finish_reason": "length"}],
        "usage": {},
    }
    with patch("httpx.post", return_value=fake):
        anthropic_client.complete(system="s",
                                  messages=[{"role": "user", "content": "в"}],
                                  max_tokens=10)
    assert anthropic_client.last_meta["truncated"] is True


def test_openrouter_paid_model_respects_budget(monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(config, "OPENROUTER_MODEL", "anthropic/claude-sonnet-4.6")
    monkeypatch.setattr(config, "MAX_BUDGET_USD", 0.01)
    import pytest as _pytest

    with _pytest.raises(anthropic_client.BudgetExceededError):
        anthropic_client.complete(
            system="s" * 200_000,
            messages=[{"role": "user", "content": "в"}],
            max_tokens=8000,
        )


def test_openrouter_free_model_skips_budget(monkeypatch):
    monkeypatch.setattr(config, "SIMULATION_MODE", False)
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(config, "OPENROUTER_MODEL", "test/model:free")
    monkeypatch.setattr(config, "MAX_BUDGET_USD", 0.01)

    fake = MagicMock()
    fake.status_code = 200
    fake.json.return_value = {
        "choices": [{"message": {"content": "ок"}, "finish_reason": "stop"}],
        "usage": {},
    }
    with patch("httpx.post", return_value=fake):
        out = anthropic_client.complete(
            system="s" * 200_000,
            messages=[{"role": "user", "content": "в"}],
            max_tokens=8000,
        )
    assert out == "ок"
