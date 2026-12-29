import os

import pyautogui
from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, DynamicsItem
from astronverse.actionlib.atomic import atomicMg
from astronverse.actionlib.types import WinPick
from astronverse.actionlib.utils import FileExistenceType, handle_existence, Credential
from astronverse.locator import PickerDomain, Point
from astronverse.winelement import (
    ElementInputType,
    MouseClickButton,
    MouseClickKeyboard,
    MouseClickType,
)
from astronverse.winelement.core import IWinEleCore
from astronverse.winelement.core_win import WinEleCore
from astronverse.winelement.error import *

WinEleCore: IWinEleCore = WinEleCore()


class WinEle:
    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        inputList=[
            atomicMg.param(
                "pick",
                formType=AtomicFormTypeMeta(type=AtomicFormType.PICK.value, params={"use": "ELEMENT"}),
            ),
        ],
    )
    def click_element(
        pick: WinPick,
        click_button: MouseClickButton = MouseClickButton.LEFT,
        click_type: MouseClickType = MouseClickType.CLICK,
        wait_time: float = 10.0,
        horizontals_offset: int = 0,
        verticals_offset: int = 0,
        keyboard_input: MouseClickKeyboard = MouseClickKeyboard.NONE,
    ):
        locator = WinEleCore.find(pick, wait_time)
        point = locator.point()

        # 按下辅助按键
        if keyboard_input != MouseClickKeyboard.NONE:
            pyautogui.keyDown(keyboard_input.value)
        try:
            locator.move(Point(point.x + int(horizontals_offset), point.y + int(verticals_offset)))
            pyautogui.click(
                clicks=1 if click_type == MouseClickType.CLICK else 2,
                button=click_button.value,
            )
        except Exception as e:
            raise e
        finally:
            # 记得释放
            if keyboard_input != MouseClickKeyboard.NONE:
                pyautogui.keyUp(keyboard_input.value)

    @staticmethod
    def _escape_sendkeys(text: str) -> str:
        """转义 uiautomation.SendKeys 特殊控制符，防止 { } ( ) + ^ % ~ 被误解析为组合键"""
        if not text:
            return ""
        escaped = []
        for ch in text:
            if ch in "{}+^%~()":
                escaped.append("{" + ch + "}")
            else:
                escaped.append(ch)
        return "".join(escaped)

    @staticmethod
    def _extract_control_text(control) -> str:
        """按 ValuePattern -> LegacyIAccessiblePattern -> TextPattern -> Name 顺序提取桌面控件真实文本"""
        if control is None:
            return ""
        for getter_name, attr_name in (
            ("GetValuePattern", "Value"),
            ("GetLegacyIAccessiblePattern", "Value"),
        ):
            getter = getattr(control, getter_name, None)
            if callable(getter):
                try:
                    pat = getter()
                    val = getattr(pat, attr_name, None) if pat is not None else None
                    if isinstance(val, str) and val != "":
                        return val
                except Exception:
                    pass
        get_text_pat = getattr(control, "GetTextPattern", None)
        if callable(get_text_pat):
            try:
                tpat = get_text_pat()
                doc_range = getattr(tpat, "DocumentRange", None) if tpat is not None else None
                get_text = getattr(doc_range, "GetText", None) if doc_range is not None else None
                if callable(get_text):
                    val = get_text(-1)
                    if isinstance(val, str) and val != "":
                        return val
            except Exception:
                pass
        name = getattr(control, "Name", "")
        return name if isinstance(name, str) else str(name or "")

    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        inputList=[
            atomicMg.param(
                "pick",
                formType=AtomicFormTypeMeta(type=AtomicFormType.PICK.value, params={"use": "ELEMENT"}),
            ),
            atomicMg.param(
                "file_path",
                formType=AtomicFormTypeMeta(
                    type=AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "folder"},
                ),
            ),
        ],
    )
    def screenshot_element(
        pick: WinPick,
        file_path: str,
        file_name: str = "桌面元素截图",
        exist_type: FileExistenceType = FileExistenceType.RENAME,
    ):
        if not file_name.endswith(".png"):
            file_name += ".png"

        if file_path:
            os.makedirs(file_path, exist_ok=True)
        new_file_path = handle_existence(os.path.join(file_path, file_name), exist_type)
        if not new_file_path:
            raise BaseException(PATH_ERROR, "拾取或保存路径有误")

        locator = WinEleCore.find(pick=pick)
        window_rect = locator.rect()
        width = max(1, int(window_rect.width()))
        height = max(1, int(window_rect.height()))
        rect = (
            max(0, int(window_rect.left)),
            max(0, int(window_rect.top)),
            width,
            height,
        )
        screenshot = pyautogui.screenshot(region=rect)
        screenshot.save(new_file_path)

    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        inputList=[
            atomicMg.param(
                "pick",
                formType=AtomicFormTypeMeta(type=AtomicFormType.PICK.value, params={"use": "ELEMENT"}),
            ),
        ],
    )
    def hover_element(pick: WinPick, wait_time: float = 10.0):
        locator = WinEleCore.find(pick, wait_time)
        locator.hover()

    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        inputList=[
            atomicMg.param(
                "pick",
                formType=AtomicFormTypeMeta(type=AtomicFormType.PICK.value, params={"use": "ELEMENT"}),
            ),
            atomicMg.param(
                "text",
                dynamics=[
                    DynamicsItem(
                        key="$this.text.show",
                        expression="return $this.input_type.value == '{}'".format(ElementInputType.KEYBOARD.value),
                    )
                ],
            ),
            atomicMg.param(
                "credential_text",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value, params={"filters": ["credential"]}),
                dynamics=[
                    DynamicsItem(
                        key="$this.credential_text.show",
                        expression=f"return $this.input_type.value == '{ElementInputType.Credential.value}'",
                    )
                ],
            ),
        ],
    )
    def input_text_element(
        pick: WinPick,
        input_type: ElementInputType = ElementInputType.KEYBOARD,
        text: str = "",
        credential_text: str = "",
        clear_first: bool = True,
        wait_time: float = 10.0,
    ):
        if pick.get("elementData", {}).get("type", None) != PickerDomain.UIA.value:
            raise BaseException(UNPICKABLE, "类型不支持{}".format(pick.get("type", None)))

        locator = WinEleCore.find(pick, wait_time)
        locator.move()
        pyautogui.click()

        import uiautomation

        if clear_first:
            cleared = False
            window_control = locator.control()
            if (
                window_control is not None
                and getattr(window_control, "ControlTypeName", "") == uiautomation.EditControl.ControlTypeName
            ):
                try:
                    pat = window_control.GetValuePattern()
                    if pat is not None:
                        pat.SetValue("")
                        cleared = True
                except Exception:
                    cleared = False
            if not cleared:
                pyautogui.press("home")
                pyautogui.hotkey("ctrl", "a")
                pyautogui.press("delete")
        else:
            pyautogui.press("end")

        if input_type == ElementInputType.KEYBOARD:
            uiautomation.SendKeys(WinEle._escape_sendkeys(text), waitTime=0.01)
        elif input_type == ElementInputType.CLIPBOARD:
            pyautogui.hotkey("ctrl", "v")
        elif input_type == ElementInputType.Credential:
            secret = Credential.get_credential(credential_text)
            uiautomation.SendKeys(WinEle._escape_sendkeys(secret), waitTime=0.01)

    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        inputList=[
            atomicMg.param(
                "pick",
                formType=AtomicFormTypeMeta(type=AtomicFormType.PICK.value, params={"use": "ELEMENT"}),
            ),
        ],
        outputList=[atomicMg.param("ele_text", types="Str")],
    )
    def get_element_text(pick: WinPick, wait_time: float = 10.0):
        locator = WinEleCore.find(pick, wait_time)
        return WinEle._extract_control_text(locator.control())

    @staticmethod
    @atomicMg.atomic(
        "WinEle",
        outputList=[
            atomicMg.param("get_similar_ele", types="List"),
        ],
    )
    def similar(pick: WinPick, wait_time: int = 10) -> list:
        if pick.get("elementData", {}).get("type", None) != PickerDomain.UIA.value:
            raise BaseException(UNPICKABLE, "类型不支持{}".format(pick.get("type", None)))

        locator_list = WinEleCore.find(pick, wait_time)
        res_list = []
        if locator_list:
            if not isinstance(locator_list, list):
                locator_list = [locator_list]
            for locator in locator_list:
                win_pick = WinPick()
                win_pick.locator = locator
                res_list.append(win_pick)
        return res_list
