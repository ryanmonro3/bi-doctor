def test_the_status_text_lists_the_top_checks(capsys):
    from bidoctor.cli.monitor_cmd import _print_usage

    rows = [{"rule_id": f"NET-00{i}", "opened": 10 - i, "days_open": 1.0, "muted_now": 0}
            for i in range(1, 10)]  # fmt: skip
    _print_usage(rows)
    out = capsys.readouterr().out.splitlines()
    assert out[1] == "Checks that opened most in the last 30 days:"
    assert len(out) == 2 + 8 and out[2].strip() == "NET-001: opened 9 times, 1 day open in all"
    _print_usage([])
    assert capsys.readouterr().out == ""
