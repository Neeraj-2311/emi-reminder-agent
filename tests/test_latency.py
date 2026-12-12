from agent.latency import summarize, turn_record


def test_turn_record_needs_a_caller_turn() -> None:
    assert turn_record("c1", {}, {"e2e_latency": 0.9}) is None, "already answered caller turn"
    rec = turn_record(
        "c1",
        {"end_of_turn_delay": 0.31234, "transcription_delay": 0.2},
        {"e2e_latency": 1.2, "llm_node_ttft": 0.45, "tts_node_ttfb": 0.2},
    )
    assert rec is not None
    assert (rec["call_id"], rec["e2e"], rec["end_of_turn"], rec["llm_ttft"]) == ("c1", 1.2, 0.312, 0.45)
    after_handoff = turn_record("c1", {"stopped_speaking_at": 100.0}, {"started_speaking_at": 102.5})
    assert after_handoff is not None and after_handoff["e2e"] == 2.5


def test_tool_turn_is_one_whose_first_audio_waited_on_a_tool() -> None:
    user, agent = {"stopped_speaking_at": 100.0}, {"started_speaking_at": 102.5, "llm_node_ttfs": 0.9}
    tool_turn = turn_record("c1", user, agent, tool_started_at=101.2)
    assert tool_turn is not None and tool_turn["tool"] and tool_turn["llm_ttfs"] == 0.9
    spoke_before_tool = turn_record("c1", user, agent, tool_started_at=103.0)
    assert spoke_before_tool is not None and not spoke_before_tool["tool"]


def test_summarize_p50_p90() -> None:
    records = [{"e2e": float(v), "llm_ttft": None} for v in range(1, 11)]
    s = summarize(records)
    assert s["e2e"] == {"p50": 5.5, "p90": 9.1, "n": 10}
    assert "llm_ttft" not in s
    assert summarize([{"e2e": 0.8}])["e2e"] == {"p50": 0.8, "p90": 0.8, "n": 1}
