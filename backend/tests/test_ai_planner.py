"""LLM planner output validation: only known, safe intents survive."""

from app.application.usecases.ai_planner import normalize_plan


def test_planner_clamps_and_swaps_ranges():
    plan = normalize_plan({
        "action": "movie", "query": "  Interstellar  ", "min_len": 9000,
        "max_len": 100, "count": 99})
    assert plan["kind"] == "movie"
    assert plan["query"] == "Interstellar"
    assert (plan["min_len"], plan["max_len"]) == (100, 900)
    assert plan["count"] == 10
    assert plan["long"] is False


def test_planner_rejects_unknown_and_publish_actions():
    assert normalize_plan({"action": "publish"}) is None
    assert normalize_plan({"action": "delete_files"}) is None
    assert normalize_plan({"action": "unsupported"})["kind"] == "unsupported"
    assert normalize_plan("not a dict") is None


def test_planner_reel_chat_and_continue_shapes():
    reel = normalize_plan({"action": "video", "topic": " discipline ",
                           "language": "english", "seconds": 500,
                           "scenes": 99})
    assert reel["kind"] == "reel"
    assert reel["topic"] == "discipline"
    assert reel["seconds"] == 90 and reel["scenes"] == 8

    chat = normalize_plan({"action": "chat", "reply": " Hello there "})
    assert chat["reply"] == "Hello there"

    cont = normalize_plan({"action": "resume", "query": "Dune"})
    assert cont["kind"] == "continue" and cont["query"] == "Dune"
    assert cont["count"] == 0

    cont3 = normalize_plan({"action": "continue", "count": 3})
    assert cont3["kind"] == "continue" and cont3["count"] == 3
    assert normalize_plan({"action": "continue", "count": 99})["count"] == 10
