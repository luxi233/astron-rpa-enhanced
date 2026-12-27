"""Unit tests for FxRateExt (CNY central parity & BOC latest FX quotations)."""

import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-finance/src",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

for mod_name in ("keyring", "loguru"):
    if mod_name not in sys.modules:
        stub = types.ModuleType(mod_name)
        if mod_name == "loguru":
            stub.logger = types.SimpleNamespace(
                info=lambda *a, **k: None,
                warning=lambda *a, **k: None,
                error=lambda *a, **k: None,
                debug=lambda *a, **k: None,
            )
        sys.modules[mod_name] = stub

from astronverse.finance.fx_rate_ext import FxRateExt  # noqa: E402


class TestFxRateExt(unittest.TestCase):
    def test_query_cny_central_parity(self):
        fake_ccpr = json.dumps(
            {
                "data": {"lastDate": "2026-12-26 09:15"},
                "records": [
                    {"vrtEName": "USD/CNY", "vrtName": "美元/人民币", "price": "7.1250"},
                    {"vrtEName": "100JPY/CNY", "vrtName": "100日元/人民币", "price": "4.6500"},
                ],
            }
        )
        res = FxRateExt.query_cny_central_parity(
            currency="美元",
            amount=100,
            _http_get=lambda url, timeout: fake_ccpr,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["currency"], "USD")
        self.assertAlmostEqual(res["rate"], 7.125)
        self.assertAlmostEqual(res["converted_amount_cny"], 712.5)

        res_jpy = FxRateExt.query_cny_central_parity(
            currency="JPY",
            amount=1000,
            _http_get=lambda url, timeout: fake_ccpr,
        )
        self.assertAlmostEqual(res_jpy["cny_per_unit"], 0.0465)
        self.assertAlmostEqual(res_jpy["converted_amount_cny"], 46.5)

    def test_query_latest_fx_rates(self):
        fake_boc_html = """
        <table>
          <tr><th>货币名称</th><th>现汇买入价</th><th>现钞买入价</th><th>现汇卖出价</th><th>现钞卖出价</th><th>中行折算价</th><th>发布时间</th></tr>
          <tr><td>美元</td><td>711.20</td><td>705.40</td><td>714.10</td><td>714.10</td><td>712.50</td><td>2026-12-26 10:00:00</td></tr>
          <tr><td>欧元</td><td>768.00</td><td>744.50</td><td>773.80</td><td>773.80</td><td>770.20</td><td>2026-12-26 10:00:00</td></tr>
        </table>
        """
        res = FxRateExt.query_latest_fx_rates(
            currency="USD",
            amount=200,
            rate_field="selling_rate",
            _http_get=lambda url, timeout: fake_boc_html,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["count"], 2)
        self.assertEqual(res["matched"]["currency"], "美元")
        self.assertAlmostEqual(res["matched"]["selling_rate"], 714.10)
        self.assertAlmostEqual(res["converted_amount_cny"], 1428.2)


if __name__ == "__main__":
    unittest.main()
