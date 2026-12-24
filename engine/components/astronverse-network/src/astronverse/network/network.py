import os.path

from astronverse.actionlib import AtomicFormType, AtomicFormTypeMeta, AtomicLevel, AtomicOption, DynamicsItem
from astronverse.actionlib.atomic import atomicMg
from astronverse.network import FileExistenceType, RequestType, SaveType, StateType
from astronverse.network.core_network import NetworkCore
from astronverse.network.error import *
from astronverse.network.utils import (
    file_is_exist,
    folder_is_exist,
    generate_local_name,
    get_exist_files,
)


class Network:
    @staticmethod
    @atomicMg.atomic(
        "Network",
        inputList=[
            atomicMg.param("url", types="Str", required=True),
            atomicMg.param("request_type"),
            atomicMg.param("headers", types="Str", required=False),
            atomicMg.param(
                "body",
                types="Str",
                dynamics=[
                    DynamicsItem(
                        key="$this.body.show",
                        expression="return [{}, {}].includes($this.request_type.value)".format(
                            repr(RequestType.POST.value), repr(RequestType.PUT.value)
                        ),
                    )
                ],
                required=False,
            ),
            atomicMg.param(
                "file_path",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "file"},
                ),
                dynamics=[
                    DynamicsItem(
                        key="$this.file_path.show",
                        expression="return $this.request_type.value == '{}'".format(RequestType.POST.value),
                    )
                ],
                required=False,
            ),
            atomicMg.param("time_out", types="Int", required=False),
            atomicMg.param("save_type", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "save_path",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "folder"},
                ),
                level=AtomicLevel.ADVANCED.value,
                dynamics=[
                    DynamicsItem(
                        key="$this.save_path.show",
                        expression="return $this.save_type.value == '{}'".format(SaveType.YES.value),
                    )
                ],
            ),
            atomicMg.param(
                "save_name",
                types="Str",
                dynamics=[
                    DynamicsItem(
                        key="$this.save_name.show",
                        expression="return $this.save_type.value == '{}'".format(SaveType.YES.value),
                    )
                ],
            ),
        ],
        outputList=[
            atomicMg.param("http_response", types="Any"),
        ],
    )
    def http_request(
        url: str = "",
        request_type: RequestType = RequestType.POST,
        headers="",
        body="",
        file_path: str = "",
        time_out: int = 60,
        save_type: SaveType = SaveType.NO,
        save_path: str = "",
        save_name: str = "",
    ):
        if time_out == "" or time_out is None:
            time_out = 60

        if request_type == RequestType.POST:
            if file_path:
                if not file_is_exist(file_path):
                    raise BaseException(
                        FILE_EXIST_FORMAT.format(file_path),
                        "指定文件不存在，请检查文件路径",
                    )
            http_response = NetworkCore.post_request(
                url=url, header=headers, body=body, files=file_path, timeout=time_out
            )
        elif request_type == RequestType.GET:
            http_response = NetworkCore.get_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.CONNECT:
            http_response = NetworkCore.connect_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.HEAD:
            http_response = NetworkCore.head_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.PUT:
            http_response = NetworkCore.put_request(url=url, header=headers, body=body, timeout=time_out)
        elif request_type == RequestType.DELETE:
            http_response = NetworkCore.delete_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.OPTIONS:
            http_response = NetworkCore.options_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.TRACE:
            http_response = NetworkCore.trace_request(url=url, header=headers, timeout=time_out)
        elif request_type == RequestType.PATCH:
            http_response = NetworkCore.patch_request(url=url, header=headers, body=body, timeout=time_out)
        else:
            raise NotImplementedError()

        if save_type == SaveType.YES:
            if not folder_is_exist(save_path):
                raise BaseException(
                    FOLDER_EXIST_FORMAT.format(save_path),
                    "文件夹不存在，请检查路径信息",
                )
            save_path = os.path.join(save_path, save_name)
            try:
                with open(save_path, "w", encoding="utf-8") as f:
                    response_str = str(http_response)
                    f.write(response_str)
                return save_path
            except Exception as e:
                raise ValueError("文件写入失败，请检查文件类型是否正确")
        else:
            return http_response

    @staticmethod
    @atomicMg.atomic(
        "Network",
        inputList=[
            atomicMg.param("url", types="Str"),
            atomicMg.param(
                "dst_dir",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"filters": [], "file_type": "folder"},
                ),
            ),
            atomicMg.param(
                "rename",
                types="Str",
                dynamics=[
                    DynamicsItem(
                        key="$this.rename.show",
                        expression="return $this.state_type.value == '{}'".format(StateType.CREATE.value),
                    )
                ],
                required=False,
            ),
            atomicMg.param("state_type", required=False),
            atomicMg.param(
                "exist_type",
                formType=AtomicFormTypeMeta(type=AtomicFormType.SELECT.value),
                required=False,
            ),
        ],
        outputList=[
            atomicMg.param("http_download_path", types="Str"),
        ],
    )
    def http_download(
        url: str = "",
        dst_dir: str = "",
        rename: str = "",
        state_type: StateType = StateType.CREATE,
        exist_type: FileExistenceType = FileExistenceType.RENAME,
    ):
        if not folder_is_exist(dst_dir):
            if state_type == StateType.CREATE:
                os.makedirs(dst_dir, exist_ok=True)
            elif state_type == StateType.ERROR:
                raise BaseException(
                    FOLDER_EXIST_FORMAT.format(dst_dir=dst_dir),
                    "指定目录不存在，请检查路径信息",
                )

        if not rename:
            file_name = url.split("/")[-1]
        else:
            file_name = rename

        if file_name in get_exist_files(dst_dir):
            if exist_type == FileExistenceType.RENAME:
                file_name = generate_local_name(get_exist_files(dst_dir), file_name)
            elif exist_type == FileExistenceType.CANCEL:
                return os.path.join(dst_dir, file_name)
            elif exist_type == FileExistenceType.OVERWRITE:
                os.remove(os.path.join(dst_dir, file_name))
            else:
                raise NotImplementedError()

        download_path = os.path.join(dst_dir, file_name)

        try:
            http_download_path = NetworkCore.http_download(url=url, dst_path=download_path)
            return http_download_path
        except BaseException as e:
            raise BaseException(HTTP_DOWNLOAD_FORMAT.format(e), "文件下载失败")

    @staticmethod
    @atomicMg.atomic(
        "Network",
        inputList=[
            atomicMg.param("url", types="Str"),
            atomicMg.param(
                "output_path",
                types="Str",
                formType=AtomicFormTypeMeta(
                    AtomicFormType.INPUT_VARIABLE_PYTHON_FILE.value,
                    params={"file_type": "file", "filters": [".txt", ".json", ".har"]},
                ),
            ),
            atomicMg.param(
                "method",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="GET", value="GET"),
                    AtomicOption(label="POST", value="POST"),
                    AtomicOption(label="PUT", value="PUT"),
                    AtomicOption(label="PATCH", value="PATCH"),
                    AtomicOption(label="DELETE", value="DELETE"),
                    AtomicOption(label="HEAD", value="HEAD"),
                ],
            ),
            atomicMg.param("headers", types="Dict", required=False, level=AtomicLevel.ADVANCED.value),
            atomicMg.param(
                "body",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.INPUT_PYTHON_TEXTAREAMODAL_VARIABLE.value),
                level=AtomicLevel.ADVANCED.value,
            ),
            atomicMg.param(
                "export_format",
                types="Str",
                required=False,
                formType=AtomicFormTypeMeta(AtomicFormType.SELECT.value),
                options=[
                    AtomicOption(label="纯文本 (txt)", value="txt"),
                    AtomicOption(label="JSON (json)", value="json"),
                    AtomicOption(label="HAR 抓包格式 (har)", value="har"),
                ],
            ),
            atomicMg.param("timeout", types="Float", required=False, level=AtomicLevel.ADVANCED.value),
        ],
        outputList=[atomicMg.param("export_result", types="Dict")],
    )
    def http_export_message(
        url: str,
        output_path: str,
        method: str = "GET",
        headers: dict | None = None,
        body: str = "",
        export_format: str = "txt",
        timeout: float = 30.0,
        _response_data: dict | None = None,
    ) -> dict:
        """Execute an HTTP request (or use captured response data) and export full HTTP message as TXT, JSON, or HAR."""
        import datetime
        import json
        import time
        import urllib.request
        from pathlib import Path

        req_method = (method or "GET").strip().upper()
        req_headers = dict(headers or {})
        req_body = str(body or "")

        if _response_data is not None:
            status_code = int(_response_data.get("status_code", 200))
            reason = str(_response_data.get("reason", "OK"))
            resp_headers = dict(_response_data.get("headers") or {})
            resp_body = str(_response_data.get("body", ""))
            elapsed_ms = float(_response_data.get("elapsed_ms", 0.0))
        else:
            t0 = time.monotonic()
            data_bytes = req_body.encode("utf-8") if req_body else None
            req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=req_method)
            with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
                status_code = int(getattr(resp, "status", 200))
                reason = str(getattr(resp, "reason", "OK"))
                resp_headers = dict(resp.headers.items())
                resp_body = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

        fmt = (export_format or "txt").strip().lower()
        out = Path(output_path).expanduser()
        out.parent.mkdir(parents=True, exist_ok=True)

        if fmt == "json":
            payload = {
                "request": {
                    "method": req_method,
                    "url": url,
                    "headers": req_headers,
                    "body": req_body,
                },
                "response": {
                    "status_code": status_code,
                    "reason": reason,
                    "headers": resp_headers,
                    "body": resp_body,
                    "elapsed_ms": elapsed_ms,
                },
            }
            out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        elif fmt == "har":
            har = {
                "log": {
                    "version": "1.2",
                    "creator": {"name": "astron-rpa", "version": "1.0"},
                    "entries": [
                        {
                            "startedDateTime": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                            "time": elapsed_ms,
                            "request": {
                                "method": req_method,
                                "url": url,
                                "httpVersion": "HTTP/1.1",
                                "headers": [{"name": k, "value": str(v)} for k, v in req_headers.items()],
                                "bodySize": len(req_body.encode("utf-8")),
                                "postData": {"mimeType": "text/plain", "text": req_body} if req_body else {},
                            },
                            "response": {
                                "status": status_code,
                                "statusText": reason,
                                "httpVersion": "HTTP/1.1",
                                "headers": [{"name": k, "value": str(v)} for k, v in resp_headers.items()],
                                "content": {"size": len(resp_body.encode("utf-8")), "text": resp_body},
                            },
                        }
                    ],
                }
            }
            out.write_text(json.dumps(har, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            req_hdr_lines = "\n".join(f"{k}: {v}" for k, v in req_headers.items())
            resp_hdr_lines = "\n".join(f"{k}: {v}" for k, v in resp_headers.items())
            raw_txt = (
                f"=== REQUEST ===\n{req_method} {url} HTTP/1.1\n{req_hdr_lines}\n\n{req_body}\n\n"
                f"=== RESPONSE ({elapsed_ms} ms) ===\nHTTP/1.1 {status_code} {reason}\n{resp_hdr_lines}\n\n{resp_body}\n"
            )
            out.write_text(raw_txt, encoding="utf-8")

        return {
            "ok": True,
            "output_path": str(out.resolve()),
            "format": fmt,
            "status_code": status_code,
            "elapsed_ms": elapsed_ms,
        }
