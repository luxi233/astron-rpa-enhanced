"""Enterprise SOAP 1.1/1.2 WebService client, XML envelope builder, and WSDL operation parser."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any
from xml.sax.saxutils import escape

import requests
from astronverse.actionlib.atomic import atomicMg

_SOAP11_NS = "http://schemas.xmlsoap.org/soap/envelope/"
_SOAP12_NS = "http://www.w3.org/2003/05/soap-envelope"


def _dict_to_xml_fragments(data: dict[str, Any]) -> str:
    parts: list[str] = []
    for k, v in (data or {}).items():
        tag = str(k).strip()
        if not tag:
            continue
        if isinstance(v, dict):
            parts.append(f"<{tag}>{_dict_to_xml_fragments(v)}</{tag}>")
        elif isinstance(v, list):
            for item in v:
                if isinstance(item, dict):
                    parts.append(f"<{tag}>{_dict_to_xml_fragments(item)}</{tag}>")
                else:
                    parts.append(f"<{tag}>{escape(str(item))}</{tag}>")
        elif v is None:
            parts.append(f"<{tag}/>")
        else:
            parts.append(f"<{tag}>{escape(str(v))}</{tag}>")
    return "".join(parts)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _xml_elem_to_dict(elem: ET.Element) -> Any:
    children = list(elem)
    if not children:
        return (elem.text or "").strip()
    out: dict[str, Any] = {}
    for ch in children:
        key = _strip_ns(ch.tag)
        val = _xml_elem_to_dict(ch)
        if key in out:
            if not isinstance(out[key], list):
                out[key] = [out[key]]
            out[key].append(val)
        else:
            out[key] = val
    return out


class SoapWebServiceExt:
    """Zero-dependency SOAP 1.1/1.2 and WSDL automation operations for legacy enterprise/ERP/HIS backends."""

    @staticmethod
    @atomicMg.atomic(
        "SoapWebServiceExt",
        inputList=[
            atomicMg.param("operation", types="Str"),
            atomicMg.param("namespace", types="Str"),
            atomicMg.param("params", types="Dict", required=False),
            atomicMg.param("headers", types="Dict", required=False),
            atomicMg.param("soap_version", types="Str", required=False),
        ],
        outputList=[atomicMg.param("envelope_xml", types="Str")],
    )
    def build_soap_envelope(
        operation: str,
        namespace: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, Any] | None = None,
        soap_version: str = "1.1",
    ) -> str:
        """Build a standards-compliant SOAP 1.1 or 1.2 XML request envelope."""
        op = str(operation or "").strip()
        ns = str(namespace or "").strip()
        if not op:
            raise ValueError("operation is required")
        env_ns = _SOAP12_NS if str(soap_version).strip() == "1.2" else _SOAP11_NS
        hdr_xml = f"<soap:Header>{_dict_to_xml_fragments(headers)}</soap:Header>" if headers else "<soap:Header/>"
        body_inner = _dict_to_xml_fragments(params or {})
        ns_attr = f' xmlns="{escape(ns)}"' if ns else ""
        return (
            '<?xml version="1.0" encoding="utf-8"?>'
            f'<soap:Envelope xmlns:soap="{env_ns}">'
            f"{hdr_xml}"
            f"<soap:Body><{op}{ns_attr}>{body_inner}</{op}></soap:Body>"
            "</soap:Envelope>"
        )

    @staticmethod
    @atomicMg.atomic(
        "SoapWebServiceExt",
        inputList=[
            atomicMg.param("endpoint_url", types="Str"),
            atomicMg.param("operation", types="Str"),
            atomicMg.param("namespace", types="Str"),
            atomicMg.param("params", types="Dict", required=False),
            atomicMg.param("soap_action", types="Str", required=False),
            atomicMg.param("soap_version", types="Str", required=False),
            atomicMg.param("timeout", types="Float", required=False),
        ],
        outputList=[atomicMg.param("soap_response", types="Dict")],
    )
    def call_soap_service(
        endpoint_url: str,
        operation: str,
        namespace: str,
        params: dict[str, Any] | None = None,
        soap_action: str = "",
        soap_version: str = "1.1",
        timeout: float = 30.0,
        _http_post: Callable[[str, bytes, dict[str, str]], tuple[int, str]] | None = None,
    ) -> dict[str, Any]:
        """Invoke a SOAP 1.1/1.2 WebService endpoint and parse the XML response body into a dict."""
        envelope = SoapWebServiceExt.build_soap_envelope(
            operation=operation,
            namespace=namespace,
            params=params,
            soap_version=soap_version,
        )
        is_12 = str(soap_version).strip() == "1.2"
        action = soap_action.strip() or (f"{namespace.rstrip('/')}/{operation}" if namespace else operation)
        http_headers = (
            {"Content-Type": f'application/soap+xml; charset=utf-8; action="{action}"'}
            if is_12
            else {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": f'"{action}"'}
        )

        if _http_post is not None:
            status_code, raw_xml = _http_post(endpoint_url, envelope.encode("utf-8"), http_headers)
        else:
            r = requests.post(endpoint_url, data=envelope.encode("utf-8"), headers=http_headers, timeout=float(timeout))
            status_code, raw_xml = int(r.status_code), r.text

        parsed_body: Any = None
        fault: Any = None
        if raw_xml.strip():
            root = ET.fromstring(raw_xml)
            for elem in root.iter():
                if _strip_ns(elem.tag) == "Body":
                    parsed_body = _xml_elem_to_dict(elem)
                    if isinstance(parsed_body, dict) and "Fault" in parsed_body:
                        fault = parsed_body["Fault"]
                    break

        return {
            "ok": 200 <= status_code < 300 and fault is None,
            "status_code": status_code,
            "fault": fault,
            "body": parsed_body,
            "raw_xml": raw_xml,
        }

    @staticmethod
    @atomicMg.atomic(
        "SoapWebServiceExt",
        inputList=[
            atomicMg.param("wsdl_xml", types="Str"),
        ],
        outputList=[atomicMg.param("wsdl_info", types="Dict")],
    )
    def parse_wsdl_operations(wsdl_xml: str) -> dict[str, Any]:
        """Extract targetNamespace, service endpoints, and operation names from a WSDL XML document."""
        root = ET.fromstring(str(wsdl_xml or "").strip())
        target_ns = root.attrib.get("targetNamespace", "")
        operations: list[str] = []
        endpoints: list[str] = []
        for elem in root.iter():
            tag = _strip_ns(elem.tag)
            if tag == "operation" and elem.attrib.get("name"):
                name = elem.attrib["name"].strip()
                if name not in operations:
                    operations.append(name)
            elif tag == "address" and elem.attrib.get("location"):
                loc = elem.attrib["location"].strip()
                if loc not in endpoints:
                    endpoints.append(loc)
        return {
            "target_namespace": target_ns,
            "endpoints": endpoints,
            "operation_count": len(operations),
            "operations": operations,
        }
