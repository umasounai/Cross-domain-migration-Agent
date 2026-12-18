"""Fixtures shared by existing workspace workflow regression tests."""

import pytest

from evals.agent.baseline import classify


@pytest.fixture
def stub_workspace_route(monkeypatch):
    """Keep the stage-level mocks focused on existing business stages."""
    def route(_model, _config, text, _history, draft):
        return classify(text, draft is not None), []

    monkeypatch.setattr("backend.agent.graph.decide_turn", route)
