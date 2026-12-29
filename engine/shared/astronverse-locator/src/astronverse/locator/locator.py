"""
定位器管理模块

提供统一的元素定位管理功能，支持多种定位器类型。
"""

import hashlib
import json
import re
import traceback
from collections import OrderedDict
from typing import Union

from astronverse.baseline.logger.logger import logger
from astronverse.locator import ILocator, PickerDomain


def uia_factory_callback():
    """获取UIA定位器工厂的回调函数"""
    from astronverse.locator.core.uia_locator import (
        uia_factory,
    )

    return uia_factory.find


def web_factory_callback():
    """获取Web定位器工厂的回调函数"""
    from astronverse.locator.core.web_locator import (
        web_factory,
    )

    return web_factory.find


def msaa_factory_callback():
    """获取MSAA定位器工厂的回调函数"""
    from astronverse.locator.core.msaa_locator import (
        msaa_factory,
    )

    return msaa_factory.find


def web_ie_factory_callback():
    try:
        from astronverse.locator.core.web_ie_locator import web_ie_factory

        return web_ie_factory.find
    except Exception as e:
        logger.info(f" 导入ie模块出现问题 {e}")
        from astronverse.locator.core.web_locator import (
            web_factory,
        )

        return web_factory.find


def jab_factory_callback():
    try:
        from astronverse.locator.core.jab_locator import jab_factory

        return jab_factory.find
    except Exception as e:
        logger.warning(f"[Locator] JAB 探针模块未安装或加载失败 ({e})，已显式降级为 UIA 定位器")
        from astronverse.locator.core.uia_locator import (
            uia_factory,
        )

        return uia_factory.find


def sap_factory_callback():
    try:
        from astronverse.locator.core.sap_locator import sap_factory

        return sap_factory.find
    except Exception as e:
        logger.warning(f"[Locator] SAP 探针模块未安装或加载失败 ({e})，已显式降级为 UIA 定位器")
        from astronverse.locator.core.uia_locator import (
            uia_factory,
        )

        return uia_factory.find


class LocatorManager:
    """管理器"""

    def __init__(self):
        self.locator_handler = {
            PickerDomain.UIA.value: [uia_factory_callback],
            PickerDomain.WEB.value: [web_factory_callback, web_ie_factory_callback],
            PickerDomain.MSAA.value: [msaa_factory_callback],
            PickerDomain.JAB.value: [jab_factory_callback],
            PickerDomain.SAP.value: [sap_factory_callback],
        }
        self.last_healing_report = None
        self._healed_cache: OrderedDict[str, dict] = OrderedDict()
        self._healed_cache_max_size: int = 256

    @staticmethod
    def _make_cache_key(element: dict) -> str:
        payload = {
            "type": element.get("type", ""),
            "picker_type": element.get("picker_type", ""),
            "app": element.get("app", ""),
            "path": element.get("path"),
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _remember_healed(self, cache_key: str, repaired_element: dict) -> None:
        self._healed_cache[cache_key] = repaired_element
        self._healed_cache.move_to_end(cache_key)
        while len(self._healed_cache) > self._healed_cache_max_size:
            self._healed_cache.popitem(last=False)

    def clear_healed_cache(self) -> None:
        """清空运行期自愈缓存"""
        self._healed_cache.clear()

    def _disambiguate_with_anchor(
        self,
        element: dict,
        result: Union[list[ILocator], ILocator, None],
        picker_type: str,
        **kwargs,
    ) -> Union[list[ILocator], ILocator, None]:
        """当单元素定位命中多个候选时，使用绑定的静态锚点进行实时几何消歧。"""
        if not isinstance(result, list) or len(result) <= 1:
            return result
        if str(picker_type or "").upper() in ("SIMILAR", "BATCH"):
            return result

        anchor_meta = element.get("anchor")
        if not isinstance(anchor_meta, dict) and isinstance(element.get("path"), dict):
            anchor_meta = element["path"].get("anchor")
        if not isinstance(anchor_meta, dict):
            return result

        anchor_selector = anchor_meta.get("selector")
        if not isinstance(anchor_selector, dict):
            return result

        try:
            from astronverse.locator.core.anchor_engine import disambiguate_by_anchor, parse_rect

            anchor_res = self.locator(
                anchor_selector,
                enable_self_healing=False,
                use_healed_cache=False,
                **kwargs,
            )
            anchor_item = anchor_res[0] if isinstance(anchor_res, list) and anchor_res else anchor_res
            if anchor_item is None:
                return result
            rect_fn = getattr(anchor_item, "rect", None)
            anchor_rect = parse_rect(rect_fn() if callable(rect_fn) else getattr(anchor_item, "rect", None))
            if anchor_rect is None:
                return result
            best = disambiguate_by_anchor(result, anchor_rect, anchor_meta)
            if best is not None:
                logger.info(
                    f"[Anchor] 锚点「{anchor_meta.get('text', '')}」几何消歧成功：{len(result)} 个候选 -> 1 个最优匹配"
                )
                return best
        except Exception as anchor_exc:
            logger.warning(f"[Anchor] 运行期锚点消歧异常，回退原始候选: {anchor_exc}")
        return result

    @staticmethod
    def parse_element_json(element_string):
        """
        使用正则匹配出里面的img图片过滤掉

        Args:
            element_string: 元素字符串

        Returns:
            解析后的元素字典
        """
        try:
            img_match = re.search(r'(,"img".*})}$', element_string)
            if img_match:
                dictionary_string = element_string[0 : img_match.regs[1][0]] + "}"
                image_dictionary_string = img_match.group(1)[7:]
                dictionary_json = json.loads(dictionary_string)
                image_dictionary = json.loads(image_dictionary_string)
                dictionary_json["img"] = image_dictionary
                return dictionary_json
        except Exception:
            pass
        return json.loads(element_string)

    def locator(self, element: Union[str, dict], **kwargs) -> Union[list[ILocator], ILocator, None]:
        """
        定位元素（支持运行期自动自愈：主定位失败时按 语义松弛 -> 多尺度CV模板 自动回退）

        Args:
            element: 元素信息，可以是字符串或字典
            **kwargs: 额外参数（支持 enable_self_healing=True, cv_confidence=0.82）

        Returns:
            定位器对象或定位器列表
        """
        # 读取element
        if isinstance(element, str):
            element = self.parse_element_json(element)

        self.last_healing_report = None
        enable_self_healing = kwargs.pop("enable_self_healing", True)
        use_healed_cache = kwargs.pop("use_healed_cache", True)
        cv_confidence = kwargs.pop("cv_confidence", 0.82)
        screen_grabber = kwargs.pop("screen_grabber", None)

        # 元素公共配置
        locator_type = element.get("type", PickerDomain.UIA.value)
        picker_type = element.get("picker_type", "")
        callbacks = self.locator_handler.get(locator_type, [])

        # 优先复用运行期自愈缓存，避免循环中重复触发主定位超时
        cache_key = self._make_cache_key(element) if use_healed_cache else None
        if cache_key and cache_key in self._healed_cache:
            cached_ele = self._healed_cache[cache_key]
            self._healed_cache.move_to_end(cache_key)
            for callback in callbacks:
                try:
                    callback_func = callback()
                    if callback_func is None:
                        continue
                    cached_result = callback_func(ele=cached_ele, picker_type=picker_type, **kwargs)
                    if cached_result is not None:
                        return self._disambiguate_with_anchor(element, cached_result, picker_type, **kwargs)
                except Exception as cache_exc:
                    logger.debug(f"[Self-Healing] Cached selector miss: {cache_exc}")
            # 缓存失效则自动淘汰，回退主定位流程
            self._healed_cache.pop(cache_key, None)

        last_error = None
        for callback in callbacks:
            try:
                callback_func = callback()
                if callback_func is None:
                    continue
                result = callback_func(ele=element, picker_type=picker_type, **kwargs)
                if result is not None:
                    return self._disambiguate_with_anchor(element, result, picker_type, **kwargs)
            except Exception as exception:
                last_error = exception
                logger.error(f"Strategy run error: {exception} {traceback.format_exc()}")

        # 主定位失败时触发运行期自动自愈闭环
        if enable_self_healing:
            try:
                from astronverse.locator.core.self_healing import SelfHealingEngine

                healed_result, report = SelfHealingEngine.attempt_heal(
                    element=element,
                    locator_type=locator_type,
                    picker_type=picker_type,
                    callbacks=callbacks,
                    cv_confidence=cv_confidence,
                    screen_grabber=screen_grabber,
                    **kwargs,
                )
                if healed_result is not None:
                    self.last_healing_report = report
                    if cache_key and report is not None and getattr(report, "repaired_element", None):
                        self._remember_healed(cache_key, report.repaired_element)
                    return healed_result
            except Exception as heal_exc:
                logger.error(f"[Self-Healing] Engine error: {heal_exc}")

        if last_error:
            raise last_error
        return None


locator = LocatorManager()
