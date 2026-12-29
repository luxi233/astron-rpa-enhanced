from contextlib import ExitStack
import json
import os

import requests
from astronverse.network.utils import is_json


class NetworkCore:
    @staticmethod
    def post_request(
        url: str = "",
        header: str = "",
        body: str = "",
        files: str = "",
        timeout: int = 60,
    ):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        json_body = None
        data_body = None
        if body:
            if is_json(body):
                json_body = json.loads(body)
            else:
                data_body = body
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        try:
            with ExitStack() as stack:
                file_arr = []
                if files:
                    files_dict = json.loads(files)
                    for key, value in files_dict.items():
                        basename = os.path.basename(value)
                        f = stack.enter_context(open(value, "rb"))
                        file_arr.append((key, (basename, f, "application/octet-stream")))

                res = requests.post(
                    url=url,
                    headers=headers,
                    data=data_body,
                    json=json_body,
                    files=file_arr if file_arr else None,
                    timeout=timeout,
                )
                return res.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def get_request(url: str = "", header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            response = requests.get(url=url, headers=headers, timeout=timeout)
            return response.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def connect_request(url: str = "", header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            with requests.Session() as session:
                req = requests.Request("CONNECT", url, headers=headers)
                prepped = session.prepare_request(req)
                response = session.send(prepped, timeout=timeout)
                return response.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def head_request(url: str, header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            response = requests.head(url, headers=headers, timeout=timeout)
            return dict(response.headers)
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def put_request(url: str = "", header: str = "", body: str = "", timeout: int = 60):
        if timeout == "" or timeout is None:
            timeout = 60
        header_dict = json.loads(header) if header else {}

        json_body = None
        data_body = None
        if body:
            if is_json(body):
                json_body = json.loads(body)
            else:
                data_body = body
                header_dict.setdefault("Content-Type", "application/x-www-form-urlencoded")
        try:
            res = requests.put(url=url, headers=header_dict, data=data_body, json=json_body, timeout=timeout)
            return res.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def delete_request(url: str, header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            response = requests.delete(url, headers=headers, timeout=timeout)
            return response.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def options_request(url: str, header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            response = requests.options(url, headers=headers, timeout=timeout)
            return response.headers.get("Allow")
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def trace_request(url: str, header: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        try:
            response = requests.request("TRACE", url, headers=headers, timeout=timeout)
            return response.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def patch_request(url: str = "", header: str = "", body: str = "", timeout: int = 60):
        timeout = timeout or 60
        headers = json.loads(header) if header else {}

        json_body = None
        data_body = None
        if body:
            if is_json(body):
                json_body = json.loads(body)
            else:
                data_body = body
                headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
        try:
            response = requests.patch(url, data=data_body, headers=headers, json=json_body, timeout=timeout)
            if not response.content:
                return ""
            try:
                return response.json()
            except ValueError:
                return response.text
        except requests.RequestException as e:
            raise Exception(f"Request failed: {e}")

    @staticmethod
    def http_download(url: str = "", dst_path: str = "", timeout: int = 120):
        timeout = timeout or 120
        parent_dir = os.path.dirname(os.path.abspath(dst_path))
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
        tmp_path = f"{dst_path}.part"
        try:
            with requests.get(url=url, stream=True, timeout=timeout) as response:
                response.raise_for_status()
                with open(tmp_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
            os.replace(tmp_path, dst_path)
            return dst_path
        except Exception:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise
