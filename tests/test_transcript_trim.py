import json

import runner


def _write(ws, lines):
    (ws / "harness_stdout.txt").write_text("".join(lines))


def _ev(**kw):
    return json.dumps(kw) + "\n"


def test_partial_messages_dropped_finals_kept(tmp_path):
    big = "x" * 5000
    lines = [_ev(type="agent_start")]
    lines += [_ev(type="message_update", message={"content": big * i}) for i in range(1, 30)]
    lines += [_ev(type="tool_execution_update", partialResult="p")]
    lines += [_ev(type="tool_execution_start", name="bash"),
              _ev(type="tool_execution_end", result="ok"),
              _ev(type="message_end", message={"content": "final"}),
              _ev(type="agent_end")]
    _write(tmp_path, lines)
    before = (tmp_path / "harness_stdout.txt").stat().st_size

    runner._trim_transcript(tmp_path)

    kept = [json.loads(l)["type"] for l in (tmp_path / "harness_stdout.txt").read_text().splitlines()]
    assert kept == ["agent_start", "tool_execution_start", "tool_execution_end", "message_end", "agent_end"]
    assert (tmp_path / "harness_stdout.txt").stat().st_size < before / 50
    assert (tmp_path / "harness_stdout_tail.txt").read_bytes() == "".join(lines).encode()[-runner.TRANSCRIPT_TAIL_BYTES:]
    assert not (tmp_path / "harness_stdout.txt.trim").exists()


def test_mid_stream_crash_keeps_truncated_line_and_raw_tail(tmp_path):
    lines = [_ev(type="agent_start"),
             _ev(type="message_update", message={"content": "y" * 100_000}),
             '{"type":"message_update","message":{"content":"cut off mid-wr']
    _write(tmp_path, lines)
    raw = "".join(lines).encode()

    runner._trim_transcript(tmp_path)

    text = (tmp_path / "harness_stdout.txt").read_text()
    assert text.splitlines()[0] == '{"type": "agent_start"}'
    assert text.endswith("cut off mid-wr")  # the unparseable last line survives
    tail = (tmp_path / "harness_stdout_tail.txt").read_bytes()
    assert tail == raw[-runner.TRANSCRIPT_TAIL_BYTES:]
    assert len(tail) == runner.TRANSCRIPT_TAIL_BYTES


def test_non_json_output_untouched(tmp_path):
    text = "plain agent log\nline two\n{not json at all\n"
    (tmp_path / "harness_stdout.txt").write_text(text)

    runner._trim_transcript(tmp_path)

    assert (tmp_path / "harness_stdout.txt").read_text() == text
    assert not (tmp_path / "harness_stdout_tail.txt").exists()
    assert not (tmp_path / "harness_stdout.txt.trim").exists()


def test_json_without_partials_untouched(tmp_path):
    lines = [_ev(type="agent_start"), _ev(type="agent_end")]
    _write(tmp_path, lines)
    runner._trim_transcript(tmp_path)
    assert (tmp_path / "harness_stdout.txt").read_text() == "".join(lines)
    assert not (tmp_path / "harness_stdout_tail.txt").exists()


def test_missing_transcript_is_harmless(tmp_path):
    runner._trim_transcript(tmp_path)
