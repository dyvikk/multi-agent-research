from fastapi.testclient import TestClient

from backend.main import AskBody, app


def test_question_is_trimmed_and_validated():
    assert AskBody(question="  Is this a valid question?  ").question == "Is this a valid question?"


def test_question_with_only_whitespace_is_rejected():
    try:
        AskBody(question="           ")
    except ValueError:
        pass
    else:
        raise AssertionError("whitespace-only questions must be rejected")


def test_resume_rejects_negative_budget_extensions():
    client = TestClient(app)
    response = client.post("/sessions/unknown/resume?extra_llm_calls=-1")
    assert response.status_code == 422
