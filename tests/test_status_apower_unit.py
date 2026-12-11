"""DEF-STATUS-APOWER-UNIT: the per-aPower power is kW (fhpPower matches p_fhp
across 852 HAR samples), shown to one decimal like the Power Flow section."""
from franklinwh_cloud.cli_commands.status import _apower_detail


def test_kw_one_decimal():
    assert _apower_detail(32.0, -3.091, "Charging") == "SoC: 32.0%  Power: -3.1 kW  Charging"


def test_unparseable_value_kept():
    assert _apower_detail("?", "?", "") == "SoC: ?%  Power: ? kW"


def test_small_power_in_kw():
    assert "Power: 0.3 kW" in _apower_detail(50, 0.26, "")
