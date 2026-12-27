"""Unit tests for DatePickerExt (7 universal date picker instructions)."""

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
for extra in (
    ROOT / "engine/shared/astronverse-baseline/src",
    ROOT / "engine/shared/astronverse-actionlib/src",
    ROOT / "engine/components/astronverse-browser/src",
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

from astronverse.browser.date_picker_ext import DatePickerExt  # noqa: E402


class TestDatePickerExt(unittest.TestCase):
    def test_all_7_date_picker_instructions(self):
        state = {"year": 2026, "month": 10, "clicked_days": [], "confirmed": False, "input_val": ""}

        def fake_js(script, payload):
            if "removeReadonly" in script:
                state["input_val"] = payload["value"]
                return {"ok": True, "value": payload["value"]}
            if "innerText" in script and "itemSelector" not in script:
                return f"{state['year']}年{state['month']}月"
            if "itemSelector" in script:
                state["clicked_days"].append(payload["text"])
                return {"clicked": True, "matched": 1, "text": payload["text"]}
            sel = payload.get("selector", "")
            if "next" in sel:
                state["month"] += 1
                if state["month"] > 12:
                    state["year"] += 1
                    state["month"] = 1
            elif "prev" in sel:
                state["month"] -= 1
                if state["month"] < 1:
                    state["year"] -= 1
                    state["month"] = 12
            elif "confirm" in sel:
                state["confirmed"] = True
            return {"clicked": True}

        # 1. select_date_web_v2
        r1 = DatePickerExt.select_date_web_v2(
            web_page=None,
            input_selector="#date2",
            target_date="2026年12月27日",
            confirm_selector="#confirm",
            _js_runner=fake_js,
        )
        self.assertTrue(r1["ok"])
        self.assertTrue(r1["confirmed"])
        self.assertEqual(r1["formatted_date"], "2026-12-27")

        # 2. select_date_web
        r2 = DatePickerExt.select_date_web(
            web_page=None,
            input_selector="#date1",
            target_date="2026/05/08",
            date_format="%Y/%m/%d",
            _js_runner=fake_js,
        )
        self.assertEqual(r2["formatted_date"], "2026/05/08")

        # 3. select_date_win
        r3 = DatePickerExt.select_date_win(
            control="mock_win_ctrl",
            target_date="2026-12-27",
            _win_runner=lambda ctrl, val, enter: {"ok": True, "ctrl": ctrl, "val": val, "enter": enter},
        )
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["detail"]["val"], "2026-12-27")

        # 4. calendar_picker_v1_web (from 2026-10 -> 2026-12 = 2 steps)
        r4 = DatePickerExt.calendar_picker_v1_web(
            web_page=None,
            target_date="2026-12-15",
            header_selector=".cal-header",
            prev_month_selector=".prev",
            next_month_selector=".next",
            _js_runner=fake_js,
        )
        self.assertTrue(r4["ok"])
        self.assertEqual(r4["nav_steps"], 2)
        self.assertIn("15", state["clicked_days"])

        # 5. calendar_picker_v2_web (range: 2026-12-10 to 2027-01-05)
        r5 = DatePickerExt.calendar_picker_v2_web(
            web_page=None,
            start_date="2026-12-10",
            end_date="2027-01-05",
            header_selector=".cal-header",
            prev_month_selector=".prev",
            next_month_selector=".next",
            confirm_selector="#confirm",
            _js_runner=fake_js,
        )
        self.assertTrue(r5["ok"])
        self.assertTrue(r5["confirmed"])
        self.assertEqual(r5["end"]["nav_steps"], 1)

        # 6. switch_by_button_web (currently 2027年1月 -> switch to 2027年3月)
        r6 = DatePickerExt.switch_by_button_web(
            web_page=None,
            display_selector=".cal-header",
            target_text="2027年3月",
            next_button_selector=".next",
            prev_button_selector=".prev",
            _js_runner=fake_js,
        )
        self.assertTrue(r6["matched"])
        self.assertEqual(r6["steps"], 2)

        # 7. click_element_by_text_web
        r7 = DatePickerExt.click_element_by_text_web(
            web_page=None,
            text="25",
            item_selector=".day",
            _js_runner=fake_js,
        )
        self.assertTrue(r7["clicked"])


if __name__ == "__main__":
    unittest.main()
