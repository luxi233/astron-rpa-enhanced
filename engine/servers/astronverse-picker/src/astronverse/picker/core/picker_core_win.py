import threading
import time
from typing import Optional

from astronverse.picker import (
    DrawResult,
    IElement,
    IPickerCore,
    PickerDomain,
    PickerSign,
    PickerType,
    Point,
    Rect,
    SmartComponentAction,
)
from astronverse.picker.engines.uia_picker import UIAElement, UIAOperate
from astronverse.picker.logger import logger
from astronverse.picker.utils.browser import BrowserControlFinder

try:
    from astronverse.locator.utils.cef_accessibility import (
        activate_cef_accessibility,
        activate_cef_tree,
        is_chromium_render_class,
    )
except ImportError:
    activate_cef_accessibility = None
    activate_cef_tree = None
    is_chromium_render_class = None


class PickerCore(IPickerCore):
    """拾取的功能集合, 比如鼠标位置，窗口，元素"""

    def __init__(self):
        self.last_point = Point(0, 0)
        self.last_element: Optional[IElement] = None
        self.last_strategy_svc = None
        self.lock = threading.Lock()

        # 保存上一次的有效绘制结果
        self.last_valid_rect: Optional[Rect] = None
        self.last_valid_tag: str = ""
        self.last_valid_domain: Optional[str] = None

        # 拾取期交互状态（延迟捕获、模式切换、父子层级穿透）
        self._domain_modes = [PickerDomain.AUTO, PickerDomain.UIA, PickerDomain.MSAA]
        self._domain_mode_idx = 0
        self._delay_until: float = 0.0
        self._hierarchy_stack: list[IElement] = []
        self._hierarchy_anchor_point: Optional[tuple[int, int]] = None

    def reset_interaction_state(self) -> None:
        """每次开始新拾取时重置交互状态"""
        self._domain_mode_idx = 0
        self._delay_until = 0.0
        self._hierarchy_stack.clear()
        self._hierarchy_anchor_point = None

    def trigger_delay(self, seconds: float = 3.0, highlight_client=None) -> None:
        """触发 F2 延迟捕获：暂停绘制指定秒数，方便用户展开悬浮菜单或下拉框"""
        self._delay_until = time.time() + max(0.5, float(seconds))
        self._hierarchy_stack.clear()
        self._hierarchy_anchor_point = None
        if highlight_client is not None:
            try:
                highlight_client.hide_wnd()
            except Exception:
                pass
        logger.info(f"[PickerCore] 已进入 F2 延迟捕获倒计时（{seconds:.1f}s），期间可自由展开悬浮菜单")

    def is_delaying(self) -> bool:
        """是否处于延迟捕获倒计时期间"""
        if self._delay_until <= 0:
            return False
        if time.time() < self._delay_until:
            return True
        self._delay_until = 0.0
        logger.info("[PickerCore] F2 延迟倒计时结束，恢复元素框选")
        return False

    def cycle_domain_mode(self) -> PickerDomain:
        """Tab 切换探测模式（AUTO -> UIA -> MSAA -> AUTO）"""
        self._domain_mode_idx = (self._domain_mode_idx + 1) % len(self._domain_modes)
        self._hierarchy_stack.clear()
        self._hierarchy_anchor_point = None
        mode = self._domain_modes[self._domain_mode_idx]
        logger.info(f"[PickerCore] 拾取探测模式切换为: {mode.name}")
        return mode

    def _format_highlight_tag(self, base_tag: str) -> str:
        mode = self._domain_modes[self._domain_mode_idx].name
        depth = len(self._hierarchy_stack)
        prefix = f"[{mode}]" if depth == 0 else f"[{mode}|父级+{depth}]"
        return f"{prefix} {base_tag}" if base_tag else prefix

    def step_hierarchy(self, delta: int, highlight_client=None) -> bool:
        """Ctrl+滚轮 / Ctrl+上下键 父子层级穿透（delta > 0 向上选父级，delta < 0 向下恢复子级）"""
        if delta == 0:
            return False
        with self.lock:
            cur = self.last_element
            if cur is None:
                return False

            changed = False
            steps = abs(int(delta))
            if delta > 0:
                for _ in range(steps):
                    parent_ele = self._resolve_parent_element(cur)
                    if parent_ele is None:
                        break
                    self._hierarchy_stack.append(cur)
                    cur = parent_ele
                    changed = True
            else:
                for _ in range(steps):
                    if not self._hierarchy_stack:
                        break
                    cur = self._hierarchy_stack.pop()
                    changed = True

            if not changed:
                return False

            self.last_element = cur
            self._hierarchy_anchor_point = (self.last_point.x, self.last_point.y)
            rect = cur.rect()
            tag = self._format_highlight_tag(cur.tag())
            self.last_valid_rect = rect
            self.last_valid_tag = tag
            self.last_valid_domain = self._get_element_domain(cur)

        if highlight_client is not None and rect is not None:
            try:
                highlight_client.draw_wnd(rect, msgs=tag)
            except Exception as e:
                logger.debug(f"[PickerCore] 层级穿透重绘失败: {e}")
        return True

    @staticmethod
    def _resolve_parent_element(element: IElement) -> Optional[IElement]:
        """解析当前元素的父级元素（优先支持 UIA 控件树向上穿透）"""
        ctrl = getattr(element, "control", None)
        if ctrl is None:
            return None
        get_parent = getattr(ctrl, "GetParentControl", None)
        if not callable(get_parent):
            return None
        try:
            parent_ctrl = get_parent()
            if parent_ctrl is None:
                return None
            # 避免穿透到桌面根节点
            if getattr(parent_ctrl, "ClassName", "") == "#32769":
                return None
            return UIAElement(control=parent_ctrl)
        except Exception:
            return None

    def _get_element_domain(self, element: IElement) -> str:
        """根据元素类型确定实际使用的 domain"""
        element_type = type(element).__name__
        if element_type == "UIAElement":
            return PickerDomain.UIA.value
        elif element_type == "WEBElement":
            return PickerDomain.WEB.value
        elif element_type == "MSAAElement":
            return PickerDomain.MSAA.value
        else:
            # 默认返回 UIA
            logger.warning(f"无法确定元素类型 {element_type}，使用默认 UIA domain")
            return PickerDomain.UIA.value

    def draw(self, svc, highlight_client, data: dict) -> DrawResult:
        """纯粹的拾取绘制功能，不包含录制相关逻辑"""
        try:
            # 更新鼠标位置
            p_x, p_y = UIAOperate.get_cursor_pos()
            self.last_point.x = p_x
            self.last_point.y = p_y
            pick_type = data.get("pick_type")

            if pick_type == PickerType.POINT:
                # 点拾取不需要绘制，但仍然是成功状态
                return DrawResult(success=True)

            elif pick_type == PickerType.WINDOW:
                return self._draw_window(svc, highlight_client, data)

            elif pick_type in [
                PickerType.ELEMENT,
                PickerType.SIMILAR,
                PickerType.BATCH,
            ]:
                return self._draw_element(svc, highlight_client, data)

            else:
                return DrawResult(success=False, error_message=f"不支持的拾取类型: {pick_type}")

        except Exception as e:
            logger.error(f"拾取绘制失败: {e}")
            return DrawResult(success=False, error_message=str(e))

    def _draw_window(self, svc, highlight_client, data: dict) -> DrawResult:
        """窗口拾取绘制"""
        start_control = UIAOperate.get_windows_by_point(self.last_point)
        result_control = UIAOperate.get_app_windows(start_control)
        if not result_control:
            return DrawResult(success=False, error_message="")
        with self.lock:
            self.last_element = UIAElement(control=result_control)
        process_id = UIAOperate.get_process_id(start_control)
        self.last_strategy_svc = svc.strategy.gen_svc(
            process_id=process_id,
            last_point=self.last_point,
            data=data,
            start_control=start_control,
            domain=PickerDomain.UIA,
        )
        rect = self.last_element.rect()
        tag = self.last_element.tag()
        highlight_client.draw_wnd(rect, msgs=tag)
        return DrawResult(
            success=True,
            rect=rect,
            app=self.last_strategy_svc.app.value,
            domain=PickerDomain.UIA.value,  # 窗口拾取总是使用 UIA
        )

    def _draw_element(self, svc, highlight_client, data: dict) -> DrawResult:
        """元素拾取绘制"""
        # 若用户刚刚通过 Ctrl+滚轮 做了层级穿透且鼠标未明显移动（<=6px），保持当前穿透选中元素
        if self._hierarchy_stack and self._hierarchy_anchor_point is not None:
            ax, ay = self._hierarchy_anchor_point
            if abs(self.last_point.x - ax) <= 6 and abs(self.last_point.y - ay) <= 6:
                with self.lock:
                    cur = self.last_element
                if cur is not None:
                    return DrawResult(
                        success=True,
                        rect=self.last_valid_rect,
                        app=self.last_strategy_svc.app.value if self.last_strategy_svc else None,
                        domain=self.last_valid_domain,
                    )
            else:
                self._hierarchy_stack.clear()
                self._hierarchy_anchor_point = None

        # 环境收集
        start_control = UIAOperate.get_windows_by_point(self.last_point)
        if not start_control:
            logger.info("拾取预处理 start_control 为空")
            return DrawResult(success=False, error_message="未找到起始控件")

        # 若悬停在 CEF/Electron 窗口上，自动递归唤醒顶层及内部 Chrome_RenderWidgetHostHWND 无障碍树
        if is_chromium_render_class is not None and (activate_cef_tree is not None or activate_cef_accessibility is not None):
            try:
                ctrl_cls = getattr(start_control, "ClassName", None)
                ctrl_hwnd = getattr(start_control, "NativeWindowHandle", 0)
                if ctrl_hwnd and is_chromium_render_class(ctrl_cls):
                    if activate_cef_tree is not None:
                        activate_cef_tree(ctrl_hwnd)
                    else:
                        activate_cef_accessibility(ctrl_hwnd)
            except Exception:
                pass

        process_id = UIAOperate.get_process_id(start_control)

        # 上下文生成
        if not svc.strategy:
            # 等待策略加载
            timeout = 10  # 10秒超时
            wait_time = 0
            while not svc.strategy and wait_time < timeout:
                time.sleep(0.1)
                wait_time += 0.1

            if not svc.strategy:
                return DrawResult(success=False, error_message="策略加载超时（10s）")

            logger.info("strategy 加载完成")

        domain = self._domain_modes[self._domain_mode_idx]
        pick_mode = data.get("pick_mode")
        if pick_mode and self._domain_mode_idx == 0:
            if pick_mode == "WebPick":
                domain = PickerDomain.AUTO_WEB
            else:
                domain = PickerDomain.AUTO_DESK
        self.last_strategy_svc = svc.strategy.gen_svc(
            process_id=process_id, last_point=self.last_point, data=data, start_control=start_control, domain=domain
        )

        # 策略运行
        res = svc.strategy.run(self.last_strategy_svc)
        if not res:
            return DrawResult(success=False, error_message="")

        with self.lock:
            self.last_element = res
        current_rect = self.last_element.rect()
        current_tag = self._format_highlight_tag(self.last_element.tag())

        # 确定实际使用的 domain
        actual_domain = self._get_element_domain(self.last_element)

        # 更新缓存
        self.last_valid_rect = current_rect
        self.last_valid_tag = current_tag
        self.last_valid_domain = actual_domain

        # 绘制
        highlight_client.draw_wnd(current_rect, msgs=current_tag)

        return DrawResult(
            success=True,
            rect=current_rect,
            app=self.last_strategy_svc.app.value,
            domain=actual_domain,
        )

    def call_pluguin(self, svc, high_light, data: dict):
        """为单独向插件通信定制"""
        import json
        import time

        pick_type = data.get("pick_type", "")
        pick_sign = data.get("pick_sign", "")
        smart_component_action = data.get("smart_component_action", "")
        # time.sleep(5)
        p_x, p_y = UIAOperate.get_cursor_pos()
        cur_point = Point(0, 0)
        cur_point.x = p_x
        cur_point.y = p_y
        # start_control = UIAOperate.get_windows_by_point(cur_point)
        data_str = data.get("data", "{}")
        data_dict = json.loads(data_str) if isinstance(data_str, str) else data_str
        data["data"] = data_dict
        # 然后从解析后的字典中获取值
        app = data_dict.get("app")
        title = data_dict.get("path", {}).get("tabTitle", "")
        parent_control = BrowserControlFinder.get_control_by_app_name(app, title)
        start_control = BrowserControlFinder.get_document_control(parent_control)
        if not start_control:
            logger.info("拾取预处理 start_control 为空")
            return "未找到浏览器，请重试"

        process_id = UIAOperate.get_process_id(start_control)
        if pick_type == PickerType.ELEMENT:
            if pick_sign == PickerSign.SMART_COMPONENT:
                # 上下文生成
                if not svc.strategy:
                    # 等待策略加载
                    timeout = 10  # 10秒超时
                    wait_time = 0
                    while not svc.strategy and wait_time < timeout:
                        time.sleep(0.1)
                        wait_time += 0.1

                    if not svc.strategy:
                        return "策略加载超时（10s）"

                    logger.info("strategy 加载完成")

                cur_strategy_svc = svc.strategy.gen_svc(
                    process_id=process_id,
                    last_point=cur_point,
                    data=data,
                    start_control=start_control,
                    domain=PickerDomain.WEB,
                )

                # 策略运行
                try:
                    res = svc.strategy.run(cur_strategy_svc)
                    if res:
                        cur_rect = res.rect()
                        cur_tag = res.tag()
                        if smart_component_action in [SmartComponentAction.PREVIOUS, SmartComponentAction.NEXT]:
                            high_light.draw_wnd(cur_rect, msgs=cur_tag)
                        return res.path(svc, cur_strategy_svc)
                except Exception as e:
                    logger.info(f"智能组件出现异常 {e}")
                    res = str(e)
                return res

    def element(self, svc, data: dict) -> dict:
        pick_type = data.get("pick_type")
        if pick_type == PickerType.POINT:
            point_data = {"x": self.last_point.x, "y": self.last_point.y}
            return {"point": point_data, "version": "1"}
        elif pick_type == PickerType.WINDOW or pick_type in [PickerType.ELEMENT, PickerType.SIMILAR, PickerType.BATCH]:
            with self.lock:
                if self.last_element:
                    return self.last_element.path(svc, self.last_strategy_svc)
                return {}
        else:
            raise NotImplementedError()
