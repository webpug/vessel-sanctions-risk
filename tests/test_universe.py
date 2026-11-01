import numpy as np
import pandas as pd

from vrisk.build import universe as u


def test_is_tanker_rules():
    assert u.is_tanker(True, "unknown", [])
    assert u.is_tanker(False, "crude", ["Crude Oil Tanker"])
    assert not u.is_tanker(True, "non_tanker", ["LNG Tanker"])       # registry says tanker, specific type says gas
    assert not u.is_tanker(True, "non_tanker", ["General Cargo"])
    assert not u.is_tanker(False, "unknown", [])


def test_build_year_model_is_monotone_and_reports_error():
    imos = np.arange(9000000, 9900000, 9000)
    years = 1990 + (imos - 9000000) // 30000
    known = pd.DataFrame({"known_build_year": years}, index=imos)
    model, stats = u.fit_build_year_model(known)
    pred = model.predict([9100000.0, 9500000.0, 9800000.0])
    assert pred[0] <= pred[1] <= pred[2]
    assert stats["n"] == len(imos) and stats["cv_mae"] < 1.0


def test_months_cover_window():
    ms = list(u.months())
    assert ms[0][0] == u.WINDOW_START and ms[-1][1] == u.WINDOW_END
    assert all(a < b for a, b in ms)
