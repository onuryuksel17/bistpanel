import pandas as pd
import pytest

from bistpanel import actions, cli

from .test_panel_actions import _prices


def test_actions_cli(tmp_path, capsys):
    prices = _prices([10.] * 20 + [5.] * 40).assign(code="AAA.E")
    other = _prices([10.] * 60).assign(code="BBB.E")
    skipped = _prices([10.] * 60).assign(code="CCC.E")
    fin = pd.DataFrame({"year": [2018, 2019], "quarter": [4, 1], "paid_in_capital": [100., 200.],
                        "ytd_dividends_paid": [0., 0.], "code": ["AAA", "AAA"]})
    inputs = pd.concat([fin, fin.assign(code="BBB", paid_in_capital=100.)])
    paths = [str(tmp_path / name) for name in ("px.csv", "items.csv", "out.csv", "events.csv")]
    pd.concat([prices, other, skipped]).to_csv(paths[0], index=False)
    inputs.to_csv(paths[1], index=False)
    args = ["actions", *paths[:2], "-o", paths[2], "--events", paths[3]]
    assert cli.main(args) == 0
    assert "CCC.E" in capsys.readouterr().err
    result = pd.read_csv(paths[2])
    events = pd.read_csv(paths[3])
    assert set(result.code) == {"AAA.E", "BBB.E"}
    assert events.code.tolist() == ["AAA.E"]
    expected = actions.monthly(actions.adjust_firm(prices, fin)[0])
    assert result.loc[result.code == "AAA.E", "ret"].tolist() == pytest.approx(expected.ret.tolist())
    with pytest.raises(SystemExit):
        cli.main(args[:-1] + [paths[0]])
    pd.concat([inputs, fin]).to_csv(paths[1], index=False)
    with pytest.raises(SystemExit):
        cli.main(args)
