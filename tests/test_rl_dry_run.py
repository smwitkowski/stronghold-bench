from rl.dry_run import main


def test_dry_run_is_one_offline_group(capsys):
    summary = main()
    assert summary == {"episodes": 4, "rewards": [-1.0, 1.0, -1.0, 1.0],
                       "advantages": [-1.0, 1.0, -1.0, 1.0], "zero_variance": False}
    assert '"episodes": 4' in capsys.readouterr().out
