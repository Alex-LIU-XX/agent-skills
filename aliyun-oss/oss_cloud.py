#!/usr/bin/env python3
"""阿里云 OSS 零依赖命令行工具（只依赖 Python 标准库）。

用法示例:
    python3 oss_cloud.py buckets
    python3 oss_cloud.py ls oss://<bucket>/<prefix>/
    python3 oss_cloud.py find <关键词> --bucket <bucket>
    python3 oss_cloud.py find <关键词> --content
    python3 oss_cloud.py stat oss://<bucket>/<key>
    python3 oss_cloud.py cat oss://<bucket>/<key>
    python3 oss_cloud.py get oss://<bucket>/<key> [本地路径]
    python3 oss_cloud.py get oss://<bucket>/<prefix>/ <本地目录> --recursive
    python3 oss_cloud.py put <本地文件> oss://<bucket>/<key>
    python3 oss_cloud.py put <本地目录> oss://<bucket>/<prefix>/
    python3 oss_cloud.py mkdir oss://<bucket>/<prefix>/
    python3 oss_cloud.py rm oss://<bucket>/<key> --yes
    python3 oss_cloud.py url oss://<bucket>/<key>
    python3 oss_cloud.py check

凭证读取顺序:
    1) 环境变量 OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET
    2) 文件 $OSS_CRED_FILE，默认 $HOME/.ossenv（KEY=VALUE，建议 chmod 600）
       （兼容 ALIBABA_CLOUD_ACCESS_KEY_ID / ALIBABA_CLOUD_ACCESS_KEY_SECRET / ALIYUN_AK / ALIYUN_SK）
    3) 默认 endpoint: $OSS_ENDPOINT 或 https://oss-cn-beijing.aliyuncs.com
       （实际桶操作会自动按 ListBuckets 返回的区域选择 endpoint）
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import email.utils
import fnmatch
import hashlib
import hmac
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

DEFAULT_ENDPOINT = "https://oss-cn-beijing.aliyuncs.com"
DEFAULT_CRED_FILE = os.path.join("~", ".ossenv")
CACHE_TTL_SECONDS = 24 * 3600
MULTIPART_THRESHOLD = int(os.environ.get("OSS_MULTIPART_THRESHOLD", str(64 * 1024 * 1024)))  # 默认 64 MiB
MULTIPART_PART_SIZE = int(os.environ.get("OSS_MULTIPART_PART_SIZE", str(16 * 1024 * 1024)))  # 默认 16 MiB
SUBRESOURCES = {
    "acl", "accessPoint", "accessPointPolicy", "append", "asyncFetch",
    "bucketArchiveDirectRead", "bucketInfo", "callback", "callback-var", "cname",
    "comp", "continuation-token", "cors", "delete", "encryption", "endTime",
    "group", "httpsConfig", "inventory", "inventoryId", "lifecycle", "link",
    "live", "location", "logging", "metaQuery", "objectInfo", "objectMeta",
    "partNumber", "policy", "position", "publicAccessBlock", "qos", "qosInfo",
    "qosRequester", "redundancyTransition", "referer", "regionList",
    "replication", "replicationLocation", "replicationProgress",
    "requestPayment", "requesterQosInfo", "resourceGroup", "resourcePool",
    "resourcePoolBuckets", "resourcePoolInfo", "response-cache-control",
    "response-content-disposition", "response-content-encoding",
    "response-content-language", "response-content-type", "response-expires",
    "restore", "security-token", "sequential", "startTime", "stat", "status",
    "style", "styleName", "symlink", "tagging", "transferAcceleration",
    "uploadId", "uploads", "versionId", "versioning", "versions", "vod",
    "website", "worm", "wormExtend", "wormId", "x-oss-access-point-name",
    "x-oss-ac-forward-allow", "x-oss-ac-source-ip", "x-oss-ac-subnet-mask",
    "x-oss-ac-vpc-id", "x-oss-async-process", "x-oss-process",
    "x-oss-redundancy-transition-taskid", "x-oss-request-payer",
    "x-oss-target-redundancy-type", "x-oss-traffic-limit",
    "x-oss-write-get-object-response",
}
BINARY_EXTS = {
    ".7z", ".avi", ".bin", ".bmp", ".bz2", ".ckpt", ".dat", ".db", ".dll", ".dmg",
    ".doc", ".docx", ".flac", ".gif", ".gz", ".h5", ".hdf5", ".ico", ".img", ".iso",
    ".jpeg", ".jpg", ".m4a", ".mkv", ".mov", ".mp3", ".mp4", ".npz", ".npy", ".ogg",
    ".onnx", ".parquet", ".pdf", ".pkl", ".png", ".pt", ".pth", ".rar", ".safetensors",
    ".so", ".tar", ".tgz", ".tif", ".tiff", ".ttf", ".wav", ".webm", ".webp", ".whl",
    ".xls", ".xlsx", ".xz", ".zip",
}


class OSSError(Exception):
    def __init__(self, status: int, code: str, message: str, request_id: str = "", details: str = ""):
        self.status = status
        self.code = code
        self.message = message
        self.request_id = request_id
        self.details = details
        super().__init__(self.format())

    def format(self) -> str:
        parts = [f"OSS 错误 (HTTP {self.status}): {self.code}"]
        if self.message:
            parts.append(self.message)
        if self.request_id:
            parts.append(f"RequestId={self.request_id}")
        if self.details:
            parts.append(self.details)
        return " | ".join(parts)


def die(msg: str, code: int = 1) -> "NoReturn":  # type: ignore[valid-type]
    print(f"错误: {msg}", file=sys.stderr)
    raise SystemExit(code)


def human_size(n: int) -> str:
    if n is None:
        return "-"
    val = float(n)
    for unit in ["B", "KB", "MB", "GB", "TB", "PB"]:
        if val < 1024 or unit == "PB":
            if unit == "B":
                return f"{int(val)}B"
            return f"{val:.1f}{unit}"
        val /= 1024
    return f"{n}B"


def short_time(s: str) -> str:
    if not s:
        return "-"
    # 2026-08-19T08:17:08.000Z -> 2026-08-19 08:17
    s = s.strip()
    if s.endswith("Z"):
        s = s[:-1]
    s = s.replace("T", " ")
    return s[:16]


def load_credentials() -> dict:
    """从环境变量或凭证文件读取 AK/SK/endpoint；只返回配置，不打印任何值。"""
    cfg: dict = {}
    cred_file = os.path.expanduser(os.environ.get("OSS_CRED_FILE") or DEFAULT_CRED_FILE)
    if os.path.isfile(cred_file):
        cfg["_source"] = cred_file
        try:
            with open(cred_file, "r", encoding="utf-8") as fh:
                for raw in fh:
                    line = raw.strip()
                    if not line or line.startswith("#"):
                        continue
                    if line.lower().startswith("export "):
                        line = line[7:].strip()
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip('"').strip("'")
                    if k:
                        cfg.setdefault(k, v)
        except OSError as exc:
            die(f"凭证文件不可读: {cred_file}: {exc}", 2)

    def pick(*names):
        for n in names:
            if os.environ.get(n):
                return os.environ[n], f"环境变量 {n}"
        for n in names:
            if cfg.get(n):
                return cfg[n], f"文件 {cred_file}"
        return "", ""

    ak, ak_src = pick("OSS_ACCESS_KEY_ID", "ALIBABA_CLOUD_ACCESS_KEY_ID", "ALIYUN_AK")
    sk, _ = pick("OSS_ACCESS_KEY_SECRET", "ALIBABA_CLOUD_ACCESS_KEY_SECRET", "ALIYUN_SK")
    ep, _ = pick("OSS_ENDPOINT")
    endpoint = ep.strip().rstrip("/") if ep else ""
    if endpoint and "://" not in endpoint:
        endpoint = "https://" + endpoint
    return {
        "ak": ak,
        "sk": sk,
        "endpoint": endpoint,
        "source": ak_src or "未知",
        "cred_file": cred_file,
        "file_exists": os.path.isfile(cred_file),
    }


def parse_xml_error(body: bytes, status: int = 0) -> OSSError:
    code = message = request_id = ""
    text = body.decode("utf-8", errors="replace")
    try:
        root = ET.fromstring(body)
        for child in root:
            tag = child.tag.split("}")[-1]
            if tag == "Code":
                code = (child.text or "").strip()
            elif tag == "Message":
                message = (child.text or "").strip()
            elif tag == "RequestId":
                request_id = (child.text or "").strip()
    except ET.ParseError:
        pass
    if not code:
        code = "UnknownError"
    return OSSError(status, code, message, request_id, details=text[:300] if not message else "")


def xml_text(node, tag: str, default: str = "") -> str:
    child = node.find(tag)
    return (child.text or "") if child is not None else default


def parse_oss_uri(uri: str) -> tuple[str, str]:
    """oss://bucket/key -> (bucket, key)"""
    if uri.startswith("oss://"):
        rest = uri[len("oss://"):]
    else:
        rest = uri
    rest = rest.lstrip("/")
    if not rest:
        die("URI 缺少 bucket: 需要形如 oss://<bucket>/<key>", 2)
    if "/" in rest:
        bucket, key = rest.split("/", 1)
    else:
        bucket, key = rest, ""
    return bucket, key


def cache_file_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join("~", ".cache")
    return os.path.expanduser(os.path.join(base, "aliyun-oss", "buckets.json"))


def load_bucket_cache() -> dict:
    path = cache_file_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save_bucket_cache(data: dict) -> None:
    path = cache_file_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = f"{path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def apply_internal(endpoint: str, internal: bool) -> str:
    if not internal:
        return endpoint
    scheme = ""
    rest = endpoint
    if "://" in endpoint:
        scheme, rest = endpoint.split("://", 1)
        scheme += "://"
    rest = rest.replace("-internal.aliyuncs.com", ".aliyuncs.com")
    rest = rest.replace(".aliyuncs.com", "-internal.aliyuncs.com")
    return scheme + rest


class OSSClient:
    def __init__(self, cred: dict, endpoint_override: str = "", internal: bool = False, timeout: int = 60):
        self.ak = cred["ak"]
        self.sk = cred["sk"]
        self.timeout = timeout
        self.internal = internal
        self.endpoint_override = endpoint_override.rstrip("/") if endpoint_override else ""
        if self.endpoint_override and "://" not in self.endpoint_override:
            self.endpoint_override = "https://" + self.endpoint_override
        self.base_endpoint = self.endpoint_override or cred.get("endpoint") or DEFAULT_ENDPOINT
        self._bucket_cache = load_bucket_cache()
        self._bucket_refresh_attempted = False

    # ---------- 签名与底层请求 ----------
    def _canonical_resource(self, bucket: str, key: str, subresources: dict) -> str:
        if not bucket:
            res = "/"
        else:
            res = f"/{bucket}/"
            if key:
                res += key.lstrip("/")
        if subresources:
            items = sorted(subresources.items())
            qs = "&".join(f"{k}={v}" if v is not None and v != "" else k for k, v in items)
            res += "?" + qs
        return res

    def _sign(self, method: str, md5: str, ctype: str, date: str, headers: dict, resource: str) -> str:
        canon_headers = "".join(
            f"{k.lower()}:{str(v).strip()}\n"
            for k, v in sorted(headers.items(), key=lambda kv: kv[0].lower())
            if k.lower().startswith("x-oss-")
        )
        string_to_sign = f"{method}\n{md5}\n{ctype}\n{date}\n{canon_headers}{resource}"
        digest = hmac.new(self.sk.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
        return f"OSS {self.ak}:{base64.b64encode(digest).decode()}"

    def _build_url(self, endpoint: str, bucket: str, key: str, params: dict) -> str:
        endpoint = endpoint.rstrip("/")
        if bucket:
            scheme = "https"
            host = endpoint
            if "://" in endpoint:
                scheme, host = endpoint.split("://", 1)
            path = "/" + urllib.parse.quote(key.lstrip("/"), safe="/-_.~") if key else "/"
            url = f"{scheme}://{bucket}.{host}{path}"
        else:
            url = endpoint + "/"
        if params:
            query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="/-_.~")
            url += "?" + query
        return url

    def _open(self, method: str, url: str, headers: dict, body=None):
        req = urllib.request.Request(url, method=method, headers=headers, data=body)
        return urllib.request.urlopen(req, timeout=self.timeout)

    def request(
        self,
        method: str,
        bucket: str = "",
        key: str = "",
        params: dict | None = None,
        headers: dict | None = None,
        body=None,
        endpoint: str | None = None,
        raw: bool = False,
        retries: int = 3,
    ):
        """发送已签名请求；raw=True 时返回 (status, headers, response 对象)，否则返回 (status, headers, bytes)。"""
        params = dict(params or {})
        headers = dict(headers or {})
        subresources = {k: v for k, v in params.items() if k in SUBRESOURCES}
        resource = self._canonical_resource(bucket, key, subresources)
        if endpoint:
            ep = endpoint
        elif bucket:
            ep = self._endpoint_for_bucket(bucket)
        else:
            ep = self.endpoint_override or self.base_endpoint
        url = self._build_url(ep, bucket, key, params)

        last_err = None
        for attempt in range(retries + 1):
            hdrs = dict(headers)
            if body is not None and not any(k.lower() == "content-type" for k in hdrs):
                hdrs["Content-Type"] = "application/octet-stream"
            date = email.utils.formatdate(usegmt=True)
            md5 = hdrs.get("Content-MD5", "")
            ctype = hdrs.get("Content-Type", "")
            hdrs["Date"] = date
            hdrs["Authorization"] = self._sign(method, md5, ctype, date, hdrs, resource)
            try:
                resp = self._open(method, url, hdrs, body)
                if raw:
                    return resp.status, dict(resp.headers), resp
                data = resp.read()
                resp_headers = dict(resp.headers)
                resp.close()
                return resp.status, resp_headers, data
            except urllib.error.HTTPError as exc:
                err_body = b""
                try:
                    err_body = exc.read()
                except Exception:
                    pass
                err = parse_xml_error(err_body, exc.code)
                if exc.code >= 500 and attempt < retries:
                    last_err = err
                    time.sleep(0.5 * (2 ** attempt))
                    continue
                # 分片上传/下载的 5xx 已在上方重试；4xx 直接抛
                raise err
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_err = OSSError(0, "NetworkError", str(exc))
                if attempt < retries:
                    time.sleep(0.5 * (2 ** attempt))
                    continue
                raise last_err
        raise last_err or OSSError(0, "NetworkError", "未知网络错误")

    # ---------- 桶与 endpoint ----------
    def list_buckets(self, refresh: bool = False) -> list[dict]:
        buckets: list[dict] = []
        marker = ""
        for _ in range(100):
            params = {"max-keys": "1000"}
            if marker:
                params["marker"] = marker
            try:
                _st, _h, data = self.request("GET", params=params, endpoint=self.endpoint_override or self.base_endpoint)
            except OSSError:
                if refresh:
                    raise
                # 无 ListBuckets 权限时退回缓存
                cached = self._bucket_cache.get("buckets") or []
                if cached:
                    return cached
                raise
            root = ET.fromstring(data)
            for bk in root.iter("Bucket"):
                buckets.append(
                    {
                        "name": xml_text(bk, "Name"),
                        "location": xml_text(bk, "Location"),
                        "endpoint": xml_text(bk, "ExtranetEndpoint"),
                        "internal_endpoint": xml_text(bk, "IntranetEndpoint"),
                        "created": xml_text(bk, "CreationDate"),
                        "storage_class": xml_text(bk, "StorageClass"),
                    }
                )
            is_trunc = xml_text(root, "IsTruncated", "false").lower() == "true"
            next_marker = xml_text(root, "NextMarker") or xml_text(root, "Marker")
            if not is_trunc or not next_marker:
                break
            marker = next_marker
        self._bucket_cache = {"fetched_at": time.time(), "buckets": buckets}
        save_bucket_cache(self._bucket_cache)
        return buckets

    def _endpoint_for_bucket(self, bucket: str) -> str:
        if self.endpoint_override:
            return self.endpoint_override
        cached = self._bucket_cache.get("buckets") or []
        for bk in cached:
            if bk.get("name") == bucket:
                ep = bk.get("internal_endpoint") if self.internal else bk.get("endpoint")
                return ep or bk.get("endpoint") or self.base_endpoint
        if not self._bucket_refresh_attempted:
            self._bucket_refresh_attempted = True
            try:
                for bk in self.list_buckets(refresh=True):
                    if bk.get("name") == bucket:
                        ep = bk.get("internal_endpoint") if self.internal else bk.get("endpoint")
                        return ep or bk.get("endpoint") or self.base_endpoint
            except OSSError:
                pass
        return self.base_endpoint

    # ---------- 对象操作 ----------
    def list_objects(self, bucket: str, prefix: str = "", delimiter: str = "/", limit: int = 500,
                     max_scan: int = 0, continuation: str = "") -> tuple[list[dict], list[str], str]:
        """返回 (objects, common_prefixes, next_token)；limit=0 表示不限制。"""
        objects: list[dict] = []
        prefixes: list[str] = []
        token = continuation
        scanned = 0
        while True:
            params = {"list-type": "2", "prefix": prefix, "max-keys": "1000", "fetch-owner": "false"}
            if delimiter:
                params["delimiter"] = delimiter
            if token:
                params["continuation-token"] = token
            _st, _h, data = self.request("GET", bucket=bucket, key="", params=params)
            root = ET.fromstring(data)
            for node in root.iter("Contents"):
                objects.append(
                    {
                        "key": xml_text(node, "Key"),
                        "size": int(xml_text(node, "Size", "0") or 0),
                        "last_modified": xml_text(node, "LastModified"),
                        "etag": xml_text(node, "ETag").strip('"'),
                        "storage_class": xml_text(node, "StorageClass"),
                    }
                )
                scanned += 1
                if limit and len(objects) >= limit:
                    return objects, prefixes, ""
            for node in root.iter("CommonPrefixes"):
                p = xml_text(node, "Prefix")
                if p:
                    prefixes.append(p)
            is_trunc = xml_text(root, "IsTruncated", "false").lower() == "true"
            token = xml_text(root, "NextContinuationToken")
            if not is_trunc or not token:
                return objects, prefixes, ""
            if limit and (len(objects) + len(prefixes)) >= limit:
                return objects, prefixes, ""
            if max_scan and scanned >= max_scan:
                return objects, prefixes, token

    def head_object(self, bucket: str, key: str) -> dict:
        _st, h, _b = self.request("HEAD", bucket=bucket, key=key)
        h_lower = {k.lower(): v for k, v in h.items()}
        meta = {k: v for k, v in h.items() if k.lower().startswith("x-oss-meta-")}
        return {
            "key": key,
            "size": int(h_lower.get("content-length", 0) or 0),
            "etag": h_lower.get("etag", "").strip('"'),
            "last_modified": h_lower.get("last-modified", ""),
            "content_type": h_lower.get("content-type", ""),
            "storage_class": h_lower.get("x-oss-storage-class", ""),
            "metadata": meta,
        }

    def initiate_multipart(self, bucket: str, key: str, content_type: str) -> str:
        headers = {"Content-Type": content_type} if content_type else {}
        _st, _h, data = self.request("POST", bucket=bucket, key=key, params={"uploads": ""}, headers=headers)
        root = ET.fromstring(data)
        upload_id = xml_text(root, "UploadId")
        if not upload_id:
            raise OSSError(0, "InvalidResponse", "InitiateMultipartUpload 未返回 UploadId")
        return upload_id

    def upload_part(self, bucket: str, key: str, upload_id: str, part_number: int, data: bytes) -> str:
        md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
        _st, h, _b = self.request(
            "PUT",
            bucket=bucket,
            key=key,
            params={"partNumber": str(part_number), "uploadId": upload_id},
            headers={"Content-MD5": md5},
            body=data,
        )
        h_lower = {k.lower(): v for k, v in h.items()}
        return h_lower.get("etag", "").strip('"')

    def complete_multipart(self, bucket: str, key: str, upload_id: str, parts: list[tuple[int, str]]) -> None:
        lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<CompleteMultipartUpload>"]
        for num, etag in parts:
            lines.append(f"  <Part><PartNumber>{num}</PartNumber><ETag>&quot;{etag}&quot;</ETag></Part>")
        lines.append("</CompleteMultipartUpload>")
        body = "\n".join(lines).encode("utf-8")
        md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
        self.request(
            "POST",
            bucket=bucket,
            key=key,
            params={"uploadId": upload_id},
            headers={"Content-Type": "application/xml", "Content-MD5": md5},
            body=body,
        )

    def abort_multipart(self, bucket: str, key: str, upload_id: str) -> None:
        try:
            self.request("DELETE", bucket=bucket, key=key, params={"uploadId": upload_id})
        except OSSError:
            pass

    def get_object_to_file(self, bucket: str, key: str, dest: str, resume: bool = True,
                           preserve_mtime: bool = False, progress: bool = False) -> dict:
        info = self.head_object(bucket, key)
        remote_size = info["size"]
        dest_dir = os.path.dirname(os.path.abspath(dest))
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)
        if os.path.isfile(dest) and not os.path.exists(dest + ".part"):
            local_size = os.path.getsize(dest)
            if local_size == remote_size:
                return {"skipped": True, "size": remote_size, "dest": dest, "reason": "already complete"}
            if not resume:
                os.remove(dest)
        part_path = dest + ".part"
        have = os.path.getsize(part_path) if os.path.isfile(part_path) else 0
        if resume and have > remote_size:
            os.remove(part_path)
            have = 0
        if resume and have == remote_size and have > 0:
            os.replace(part_path, dest)
            return {"skipped": True, "size": remote_size, "dest": dest, "reason": "resumed complete"}
        if not resume and os.path.isfile(part_path):
            os.remove(part_path)
            have = 0

        start = have if resume else 0
        headers = {}
        if start > 0:
            headers["Range"] = f"bytes={start}-"
        _st, resp_headers, resp = self.request("GET", bucket=bucket, key=key, headers=headers, raw=True)
        status = _st
        mode = "ab" if start > 0 and status == 206 else "wb"
        total = remote_size
        written = start if mode == "ab" else 0
        t0 = time.time()
        last_print = 0.0
        try:
            with open(part_path, mode) as fh:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    fh.write(chunk)
                    written += len(chunk)
                    if progress and sys.stderr.isatty():
                        now = time.time()
                        if now - last_print > 0.2:
                            last_print = now
                            pct = (written / total * 100) if total else 0
                            speed = written / max(now - t0, 0.001)
                            sys.stderr.write(
                                f"\r  {os.path.basename(dest)} {pct:5.1f}% "
                                f"{human_size(written)}/{human_size(total)} {human_size(int(speed))}/s"
                            )
                            sys.stderr.flush()
        finally:
            try:
                resp.close()
            except Exception:
                pass
        if progress and sys.stderr.isatty():
            sys.stderr.write("\n")
        final_size = os.path.getsize(part_path)
        if final_size != remote_size:
            raise OSSError(
                0,
                "SizeMismatch",
                f"下载大小不一致: {final_size} != {remote_size}，保留 .part 供续传: {part_path}",
            )
        os.replace(part_path, dest)
        if preserve_mtime:
            try:
                dt = email.utils.parsedate_to_datetime(info.get("last_modified") or "")
                ts = dt.timestamp()
                os.utime(dest, (ts, ts))
            except Exception:
                pass
        return {"skipped": False, "size": remote_size, "dest": dest}

    def put_object_from_file(self, bucket: str, key: str, src: str, content_type: str = "",
                             progress: bool = False) -> dict:
        size = os.path.getsize(src)
        ctype = content_type or mimetypes.guess_type(src)[0] or "application/octet-stream"
        if size < MULTIPART_THRESHOLD:
            with open(src, "rb") as fh:
                data = fh.read()
            md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
            self.request(
                "PUT",
                bucket=bucket,
                key=key,
                headers={"Content-Type": ctype, "Content-MD5": md5},
                body=data,
            )
            return {"size": size, "multipart": False}
        part_size = MULTIPART_PART_SIZE
        if size / part_size > 9000:
            part_size = ((size // 9000) + 1 + 1024 * 1024 - 1) // (1024 * 1024) * (1024 * 1024)
        upload_id = self.initiate_multipart(bucket, key, ctype)
        parts: list[tuple[int, str]] = []
        try:
            with open(src, "rb") as fh:
                part_number = 1
                t0 = time.time()
                done = 0
                while True:
                    chunk = fh.read(part_size)
                    if not chunk:
                        break
                    etag = ""
                    for attempt in range(4):
                        try:
                            etag = self.upload_part(bucket, key, upload_id, part_number, chunk)
                            break
                        except OSSError as exc:
                            if exc.status >= 500 or exc.status == 0:
                                if attempt == 3:
                                    raise
                                time.sleep(0.5 * (2 ** attempt))
                                continue
                            raise
                    parts.append((part_number, etag))
                    done += len(chunk)
                    if progress and sys.stderr.isatty():
                        pct = done / size * 100
                        speed = done / max(time.time() - t0, 0.001)
                        sys.stderr.write(
                            f"\r  {os.path.basename(src)} {pct:5.1f}% "
                            f"{human_size(done)}/{human_size(size)} {human_size(int(speed))}/s"
                        )
                        sys.stderr.flush()
                    part_number += 1
            if progress and sys.stderr.isatty():
                sys.stderr.write("\n")
            self.complete_multipart(bucket, key, upload_id, parts)
            return {"size": size, "multipart": True, "parts": len(parts)}
        except Exception:
            self.abort_multipart(bucket, key, upload_id)
            raise

    def delete_objects_batch(self, bucket: str, keys: list[str]) -> None:
        if not keys:
            return
        chunks = [keys[i:i + 1000] for i in range(0, len(keys), 1000)]
        for chunk in chunks:
            lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<Delete>", "<Quiet>true</Quiet>"]
            for k in chunk:
                esc = k.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                lines.append(f"<Object><Key>{esc}</Key></Object>")
            lines.append("</Delete>")
            body = "\n".join(lines).encode("utf-8")
            md5 = base64.b64encode(hashlib.md5(body).digest()).decode()
            self.request(
                "POST",
                bucket=bucket,
                key="",
                params={"delete": ""},
                headers={"Content-Type": "application/xml", "Content-MD5": md5},
                body=body,
            )

    def presigned_url(self, bucket: str, key: str, expires: int = 3600) -> str:
        ep = self._endpoint_for_bucket(bucket)
        url = self._build_url(ep, bucket, key, {})
        deadline = str(int(time.time()) + expires)
        resource = self._canonical_resource(bucket, key, {})
        sts = f"GET\n\n\n{deadline}\n{resource}"
        sig = base64.b64encode(
            hmac.new(self.sk.encode("utf-8"), sts.encode("utf-8"), hashlib.sha1).digest()
        ).decode()
        query = urllib.parse.urlencode(
            {"OSSAccessKeyId": self.ak, "Expires": deadline, "Signature": sig},
            quote_via=urllib.parse.quote,
            safe="",
        )
        return url + "?" + query


# ------------------------- 输出辅助 -------------------------


def print_buckets(buckets: list[dict], as_json: bool) -> None:
    if as_json:
        print(json.dumps(buckets, ensure_ascii=False, indent=2))
        return
    if not buckets:
        print("（没有桶）")
        return
    name_w = max(4, min(48, max(len(b.get("name", "")) for b in buckets)))
    print(f"{'BUCKET':<{name_w}}  {'REGION':<18}  {'CREATED':<17}  ENDPOINT")
    for b in sorted(buckets, key=lambda x: x.get("name", "")):
        print(
            f"{b.get('name', ''):<{name_w}}  {b.get('location', ''):<18}  "
            f"{short_time(b.get('created', '')):<17}  {b.get('endpoint', '')}"
        )


def print_objects(bucket: str, objects: list[dict], prefixes: list[str], as_json: bool, long_mode: bool,
                  limit_hit: bool) -> None:
    if as_json:
        print(json.dumps({"bucket": bucket, "prefixes": prefixes, "objects": objects}, ensure_ascii=False, indent=2))
        return
    for p in prefixes:
        print(f"{'DIR':>10}  {'-':<16}  oss://{bucket}/{p}")
    for o in objects:
        if long_mode:
            print(
                f"{human_size(o['size']):>10}  {short_time(o.get('last_modified', '')):<16}  "
                f"oss://{bucket}/{o['key']}"
            )
        else:
            print(f"{human_size(o['size']):>10}  oss://{bucket}/{o['key']}")
    if limit_hit:
        print("... 结果已截断（用 --limit / --all 查看更多）")


def match_key(key: str, args, patterns: list[str]) -> bool:
    if args.ext:
        exts = [e if e.startswith(".") else "." + e for e in args.ext]
        if not any(key.lower().endswith(e.lower()) for e in exts):
            return False
    if args.glob:
        cand = key.lower() if args.ignore_case else key
        pat = args.glob.lower() if args.ignore_case else args.glob
        if not fnmatch.fnmatch(cand, pat):
            return False
    if args.regex:
        flags = re.IGNORECASE if args.ignore_case else 0
        if not re.search(args.regex, key, flags):
            return False
    for kw in patterns:
        needle, hay = (kw.lower(), key.lower()) if args.ignore_case else (kw, key)
        if needle not in hay:
            return False
    return True


def content_is_text_like(key: str, args) -> bool:
    if args.all_files:
        return True
    _, ext = os.path.splitext(key.lower())
    return ext not in BINARY_EXTS


def fetch_text_matches(client: OSSClient, bucket: str, key: str, size: int, max_bytes: int,
                       patterns: list[str], args) -> list[tuple[int, str]]:
    """下载小对象并做全文匹配，返回 [(行号, 行内容), ...]。"""
    if size > max_bytes:
        return []
    if not content_is_text_like(key, args):
        return []
    try:
        _st, _h, data = client.request("GET", bucket=bucket, key=key)
    except OSSError:
        return []
    if b"\x00" in data[:8192]:
        return []
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return []
    flags = re.IGNORECASE if args.ignore_case else 0
    found: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        ok = True
        for kw in patterns:
            if args.regex:
                if not re.search(kw, line, flags):
                    ok = False
                    break
            else:
                hay, needle = (line.lower(), kw.lower()) if args.ignore_case else (line, kw)
                if needle not in hay:
                    ok = False
                    break
        if ok:
            found.append((lineno, line.strip()[:300]))
            if len(found) >= 5:
                break
    return found


# ------------------------- 子命令 -------------------------


def cmd_buckets(client: OSSClient, args) -> int:
    buckets = client.list_buckets(refresh=True)
    print_buckets(buckets, args.json)
    return 0


def cmd_ls(client: OSSClient, args) -> int:
    target = args.target
    if not target:
        return cmd_buckets(client, args)
    bucket, prefix = parse_oss_uri(target)
    if not target.startswith("oss://") and "/" not in target and args.prefix:
        prefix = args.prefix
    if prefix and not prefix.endswith("/") and args.prefix is None and target.endswith("/"):
        pass
    delimiter = "" if args.recursive else "/"
    limit = 0 if args.all else args.limit
    objs, prefixes, _token = client.list_objects(bucket, prefix=prefix, delimiter=delimiter, limit=limit)
    limit_hit = bool(limit and (len(objs) + len(prefixes)) >= limit)
    if not args.json:
        print(f"oss://{bucket}/{prefix}  ({len(prefixes)} 个目录, {len(objs)} 个对象)")
    print_objects(bucket, objs, prefixes, args.json, args.long, limit_hit)
    return 0


def cmd_find(client: OSSClient, args) -> int:
    patterns = list(args.keywords or [])
    if not patterns and not args.glob and not args.regex:
        die("find 需要至少一个关键词（或 --glob / --regex）", 2)
    content_patterns = patterns or ([args.regex] if args.regex else [])
    if args.prefix and args.prefix.startswith("oss://"):
        scope_bucket, scope_prefix = parse_oss_uri(args.prefix)
        scope = [(scope_bucket, scope_prefix)]
    elif args.bucket:
        scope = [(args.bucket, args.prefix or "")]
    elif args.prefix:
        die("--prefix 为普通路径时必须配合 --bucket 使用，或直接写完整 oss://<bucket>/<prefix>/", 2)
    else:
        scope = [(b["name"], "") for b in client.list_buckets()]

    def content_ok(key: str, size: int) -> bool:
        if size > args.max_content_bytes:
            return False
        if not content_is_text_like(key, args):
            return False
        if args.ext:
            exts = [e if e.startswith(".") else "." + e for e in args.ext]
            if not any(key.lower().endswith(e.lower()) for e in exts):
                return False
        if args.glob:
            cand = key.lower() if args.ignore_case else key
            pat = args.glob.lower() if args.ignore_case else args.glob
            if not fnmatch.fnmatch(cand, pat):
                return False
        return True

    limit = 0 if args.all else args.limit
    max_scan = args.max_scan
    if args.content and max_scan == 200000:
        max_scan = 5000  # 内容检索默认只扫描前 5000 个候选对象，避免误下载海量文件
    matches: list[dict] = []
    scanned = 0
    scanned_buckets = 0
    truncated = False
    content_candidates: list[tuple[str, dict]] = []
    skipped_buckets: list[str] = []

    for bucket, prefix in scope:
        try:
            token = ""
            while True:
                params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
                if token:
                    params["continuation-token"] = token
                try:
                    _st, _h, data = client.request("GET", bucket=bucket, key="", params=params)
                except OSSError as exc:
                    if args.bucket or args.prefix:
                        raise
                    skipped_buckets.append(f"{bucket}({exc.code})")
                    break
                root = ET.fromstring(data)
                for node in root.iter("Contents"):
                    key = xml_text(node, "Key")
                    item = {
                        "bucket": bucket,
                        "key": key,
                        "size": int(xml_text(node, "Size", "0") or 0),
                        "last_modified": xml_text(node, "LastModified"),
                    }
                    scanned += 1
                    if args.content:
                        if content_ok(key, item["size"]):
                            content_candidates.append((bucket, item))
                    else:
                        if match_key(key, args, patterns):
                            matches.append(item)
                            if limit and len(matches) >= limit:
                                truncated = True
                                break
                    if max_scan and scanned >= max_scan:
                        truncated = True
                        break
                if truncated and limit and len(matches) >= limit:
                    break
                if truncated and max_scan and scanned >= max_scan:
                    break
                is_trunc = xml_text(root, "IsTruncated", "false").lower() == "true"
                token = xml_text(root, "NextContinuationToken")
                if not is_trunc or not token:
                    break
            scanned_buckets += 1
            if (limit and len(matches) >= limit) or (max_scan and scanned >= max_scan):
                break
        except OSSError as exc:
            if args.bucket or args.prefix:
                die(str(exc), 1)
            skipped_buckets.append(f"{bucket}({exc.code})")

    if args.content:
        # 内容匹配：并发拉取候选对象（受 limit 与 max_scan 约束）
        def worker(pair):
            bucket, item = pair
            return bucket, item, fetch_text_matches(
                client, bucket, item["key"], item["size"], args.max_content_bytes, content_patterns, args
            )

        workers = max(1, args.jobs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(worker, pair) for pair in content_candidates]
            for fut in concurrent.futures.as_completed(futures):
                bucket, item, hits = fut.result()
                if not hits:
                    continue
                matches.append({**item, "bucket": bucket, "hits": hits})
                if limit and len(matches) >= limit:
                    truncated = True
                    for f in futures:
                        f.cancel()
                    break
        matches.sort(key=lambda m: (m["bucket"], m["key"]))

    if args.json:
        print(json.dumps({
            "scanned_objects": scanned,
            "scanned_buckets": scanned_buckets,
            "truncated": truncated,
            "matches": matches,
        }, ensure_ascii=False, indent=2))
        return 0

    if skipped_buckets:
        print(f"[跳过] {len(skipped_buckets)} 个桶不可访问: {', '.join(skipped_buckets)}", file=sys.stderr)
    print(
        f"扫描 {scanned_buckets} 个桶 / {scanned} 个对象，命中 {len(matches)} 个"
        + ("（结果已截断，可调大 --limit / --max-scan）" if truncated else ""),
        file=sys.stderr,
    )
    for m in matches:
        if args.content:
            print(f"oss://{m['bucket']}/{m['key']}  ({human_size(m['size'])})")
            for lineno, line in m.get("hits", []):
                print(f"    L{lineno}: {line}")
        elif args.long:
            print(f"{human_size(m['size']):>10}  {short_time(m.get('last_modified', '')):<16}  oss://{m['bucket']}/{m['key']}")
        else:
            print(f"oss://{m['bucket']}/{m['key']}  {human_size(m['size'])}")
    return 0


def cmd_stat(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    info = client.head_object(bucket, key)
    info["uri"] = f"oss://{bucket}/{key}"
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    print(f"URI:          {info['uri']}")
    print(f"大小:         {human_size(info['size'])} ({info['size']} 字节)")
    print(f"ETag:         {info['etag']}")
    print(f"最后修改:     {info['last_modified']}")
    print(f"Content-Type: {info['content_type']}")
    if info.get("storage_class"):
        print(f"存储类型:     {info['storage_class']}")
    for k, v in info.get("metadata", {}).items():
        print(f"{k}: {v}")
    return 0


def cmd_cat(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    info = client.head_object(bucket, key)
    if args.max_bytes and info["size"] > args.max_bytes:
        die(f"对象 {info['size']} 字节，超过 --max-bytes {args.max_bytes}，拒绝直接输出；请先 get 下载", 1)
    _st, _h, data = client.request("GET", bucket=bucket, key=key)
    try:
        text = data.decode("utf-8")
        sys.stdout.write(text)
        if text and not text.endswith("\n"):
            sys.stdout.write("\n")
    except UnicodeDecodeError:
        sys.stdout.buffer.write(data)
        if data and not data.endswith(b"\n"):
            sys.stdout.buffer.write(b"\n")
    return 0


def safe_join(base: str, rel: str) -> str:
    rel = rel.replace("\\", "/")
    parts = [p for p in rel.split("/") if p not in ("", ".", "..")]
    return os.path.join(base, *parts) if parts else base


def cmd_get(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    recursive = args.recursive or key.endswith("/")
    if recursive:
        prefix = key if key.endswith("/") or key == "" else key + "/"
        dest_dir = args.dest or "."
        all_objs, _prefixes, _token = client.list_objects(
            bucket, prefix=prefix, delimiter="", limit=0, max_scan=0
        )
        files = [o for o in all_objs if not o["key"].endswith("/")]
        if not files:
            print(f"前缀下没有可下载的对象: oss://{bucket}/{prefix}")
            return 0
        os.makedirs(dest_dir, exist_ok=True)
        print(f"准备下载 {len(files)} 个对象 -> {dest_dir}/")

        def one(obj):
            rel = obj["key"][len(prefix):] if obj["key"].startswith(prefix) else obj["key"]
            target = safe_join(dest_dir, rel)
            res = client.get_object_to_file(
                bucket, obj["key"], target, resume=args.resume, preserve_mtime=args.preserve_mtime,
                progress=False,
            )
            return target, res

        failed = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = {pool.submit(one, o): o for o in files}
            for fut in concurrent.futures.as_completed(futs):
                obj = futs[fut]
                try:
                    target, res = fut.result()
                    state = "跳过(已完整)" if res.get("skipped") else "完成"
                    print(f"[{state}] {human_size(res['size']):>9}  {target}")
                except Exception as exc:
                    failed += 1
                    print(f"[失败] oss://{bucket}/{obj['key']}: {exc}", file=sys.stderr)
        return 1 if failed else 0

    if not key:
        die("get 需要对象 key 或目录前缀（以 / 结尾）", 2)
    dest = args.dest
    if not dest:
        dest = os.path.basename(key.rstrip("/")) or "download"
    elif dest.endswith("/") or os.path.isdir(dest):
        os.makedirs(dest, exist_ok=True)
        dest = os.path.join(dest, os.path.basename(key.rstrip("/")))
    res = client.get_object_to_file(
        bucket, key, dest, resume=args.resume, preserve_mtime=args.preserve_mtime, progress=args.progress
    )
    if res.get("skipped"):
        print(f"跳过（本地已完整）: {dest}  ({human_size(res['size'])})")
    else:
        print(f"下载完成: oss://{bucket}/{key} -> {dest}  ({human_size(res['size'])})")
    return 0


def cmd_put(client: OSSClient, args) -> int:
    local = args.local
    if not os.path.exists(local):
        die(f"本地路径不存在: {local}", 1)
    bucket, key = parse_oss_uri(args.uri)
    if os.path.isdir(local):
        prefix = key
        if prefix and not prefix.endswith("/"):
            prefix += "/"
        if not prefix:
            prefix = os.path.basename(os.path.abspath(local)) + "/"
        files: list[tuple[str, str]] = []
        for root, _dirs, names in os.walk(local):
            for name in names:
                full = os.path.join(root, name)
                rel = os.path.relpath(full, local).replace(os.sep, "/")
                files.append((full, prefix + rel))
        if not files:
            print("本地目录为空，无文件可上传")
            return 0
        print(f"准备上传 {len(files)} 个文件 -> oss://{bucket}/{prefix}")

        def one(pair):
            full, remote_key = pair
            res = client.put_object_from_file(bucket, remote_key, full, progress=False)
            return full, remote_key, res

        failed = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
            futs = [pool.submit(one, p) for p in files]
            for fut in concurrent.futures.as_completed(futs):
                try:
                    full, remote_key, res = fut.result()
                    print(f"[完成] {human_size(res['size']):>9}  {full} -> oss://{bucket}/{remote_key}")
                except Exception as exc:
                    failed += 1
                    print(f"[失败] {exc}", file=sys.stderr)
        return 1 if failed else 0

    if not key or key.endswith("/"):
        key = key + os.path.basename(local)
    res = client.put_object_from_file(bucket, key, local, progress=args.progress)
    extra = f"（分片 {res['parts']} 片）" if res.get("multipart") else ""
    print(f"上传完成: {local} -> oss://{bucket}/{key}  ({human_size(res['size'])}){extra}")
    return 0


def cmd_mkdir(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    if not key.endswith("/"):
        key += "/"
    client.request("PUT", bucket=bucket, key=key, headers={"Content-Type": "application/octet-stream"}, body=b"")
    print(f"已创建目录标记: oss://{bucket}/{key}")
    return 0


def cmd_rm(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    recursive = args.recursive or key.endswith("/")
    if not recursive:
        if not args.yes:
            print(f"[预演] 将删除对象: oss://{bucket}/{key}（加 --yes 才真正执行）")
            return 1
        client.request("DELETE", bucket=bucket, key=key)
        print(f"已删除: oss://{bucket}/{key}")
        return 0
    prefix = key if key.endswith("/") or key == "" else key + "/"
    keys: list[str] = []
    token = ""
    while True:
        params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if token:
            params["continuation-token"] = token
        _st, _h, data = client.request("GET", bucket=bucket, key="", params=params)
        root = ET.fromstring(data)
        for node in root.iter("Contents"):
            keys.append(xml_text(node, "Key"))
        if xml_text(root, "IsTruncated", "false").lower() != "true":
            break
        token = xml_text(root, "NextContinuationToken")
    if not keys:
        print(f"前缀下没有对象: oss://{bucket}/{prefix}")
        return 0
    if not args.yes:
        for k in keys[:20]:
            print(f"[预演] 将删除: oss://{bucket}/{k}")
        if len(keys) > 20:
            print(f"... 共 {len(keys)} 个对象")
        print("加 --yes 才真正执行批量删除")
        return 1
    client.delete_objects_batch(bucket, keys)
    print(f"已删除 {len(keys)} 个对象: oss://{bucket}/{prefix}")
    return 0


def cmd_url(client: OSSClient, args) -> int:
    bucket, key = parse_oss_uri(args.uri)
    print(client.presigned_url(bucket, key, expires=args.expires))
    return 0


def cmd_check(client: OSSClient, args) -> int:
    cred = load_credentials()
    print(f"凭证来源:     {cred['source']}")
    print(f"AK:           {'已配置' if cred['ak'] else '缺失（不打印明文）'} ({len(cred['ak'])} 字符)")
    print(f"SK:           {'已配置' if cred['sk'] else '缺失（不打印明文）'} ({len(cred['sk'])} 字符)")
    print(f"默认 endpoint: {client.base_endpoint}")
    try:
        buckets = client.list_buckets(refresh=True)
        print(f"连通性:       OK，可见 {len(buckets)} 个桶")
        print_buckets(buckets, args.json)
        return 0
    except OSSError as exc:
        print(f"连通性:       失败 — {exc}", file=sys.stderr)
        return 1


# ------------------------- argparse -------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="oss_cloud.py",
        description="阿里云 OSS 零依赖命令行工具（ls/find/stat/cat/get/put/mkdir/rm/url/check）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python3 oss_cloud.py buckets\n"
            "  python3 oss_cloud.py ls oss://<bucket>/<prefix>/\n"
            "  python3 oss_cloud.py find report --bucket <bucket>\n"
            "  python3 oss_cloud.py find 关键词 --content\n"
            "  python3 oss_cloud.py get oss://<bucket>/<key> ./local_file\n"
            "  python3 oss_cloud.py put ./local_file oss://<bucket>/<key>\n"
        ),
    )
    p.add_argument("--endpoint", default="", help="强制指定 endpoint（默认按桶所在区域自动选择）")
    p.add_argument("--internal", action="store_true", help="使用内网 endpoint（同 VPC 内更快）")
    p.add_argument("--timeout", type=int, default=60, help="网络超时秒数（默认 60）")
    sub = p.add_subparsers(dest="command", metavar="<command>")

    def add(name, help_text, func):
        sp = sub.add_parser(name, help=help_text)
        sp.set_defaults(func=func)
        return sp

    sp = add("check", "检查凭证与连通性，并列出可见桶", cmd_check)
    sp.add_argument("--json", action="store_true")

    sp = add("buckets", "列出所有桶", cmd_buckets)
    sp.add_argument("--json", action="store_true")

    sp = add("ls", "列出桶内对象/前缀", cmd_ls)
    sp.add_argument("target", nargs="?", default="", help="oss://<bucket>/<prefix> 或 <bucket>")
    sp.add_argument("--prefix", default=None, help="配合裸 bucket 使用时指定 prefix")
    sp.add_argument("--recursive", "-r", action="store_true", help="递归列出（不分隔目录）")
    sp.add_argument("--long", "-l", action="store_true", help="显示大小与修改时间")
    sp.add_argument("--limit", type=int, default=500, help="最多显示条数（默认 500）")
    sp.add_argument("--all", action="store_true", help="不限制条数")
    sp.add_argument("--json", action="store_true")

    sp = add("find", "按对象名或内容搜索（默认跨所有桶）", cmd_find)
    sp.add_argument("keywords", nargs="*", help="关键词（多个关键词需同时命中，不区分大小写）")
    sp.add_argument("--bucket", default="", help="只搜指定桶")
    sp.add_argument("--prefix", default="", help="限定前缀，形如 oss://<bucket>/<prefix>/")
    sp.add_argument("--ext", action="append", default=[], help="限定扩展名，可重复，如 --ext .json")
    sp.add_argument("--glob", default="", help="按 glob 匹配对象名，如 '*.parquet'")
    sp.add_argument("--regex", default="", help="按正则匹配对象名或内容")
    sp.add_argument("--content", action="store_true", help="搜索文本内容（默认只扫小文本对象）")
    sp.add_argument("--ignore-case", action="store_true", default=True, help="忽略大小写（默认开启）")
    sp.add_argument("--case-sensitive", dest="ignore_case", action="store_false", help="区分大小写")
    sp.add_argument("--max-content-bytes", type=int, default=1024 * 1024, help="内容搜索单对象大小上限（默认 1MiB）")
    sp.add_argument("--all-files", action="store_true", help="内容搜索不跳过二进制后缀（仍会跳过含 NUL 的文件）")
    sp.add_argument("--jobs", type=int, default=8, help="内容搜索并发数（默认 8）")
    sp.add_argument("--limit", type=int, default=50, help="最多返回命中数（默认 50）")
    sp.add_argument("--all", action="store_true", help="不限制命中数")
    sp.add_argument("--max-scan", type=int, default=200000, help="最多扫描对象数（默认 200000）")
    sp.add_argument("--long", "-l", action="store_true", help="结果附带大小与修改时间")
    sp.add_argument("--json", action="store_true")

    sp = add("stat", "查看单个对象元信息", cmd_stat)
    sp.add_argument("uri", help="oss://<bucket>/<key>")
    sp.add_argument("--json", action="store_true")

    sp = add("cat", "输出文本对象内容到 stdout", cmd_cat)
    sp.add_argument("uri", help="oss://<bucket>/<key>")
    sp.add_argument("--max-bytes", type=int, default=2 * 1024 * 1024, help="最大允许字节数（默认 2MiB）")

    sp = add("get", "下载对象或目录前缀（默认幂等+断点续传）", cmd_get)
    sp.add_argument("uri", help="oss://<bucket>/<key> 或 oss://<bucket>/<prefix>/")
    sp.add_argument("dest", nargs="?", default="", help="本地文件或目录（默认当前目录/按 key 名）")
    sp.add_argument("--recursive", "-r", action="store_true", help="下载整个前缀")
    sp.add_argument("--no-resume", dest="resume", action="store_false", help="禁用断点续传，强制重下")
    sp.set_defaults(resume=True)
    sp.add_argument("--preserve-mtime", action="store_true", help="保留对象最后修改时间")
    sp.add_argument("--jobs", type=int, default=4, help="递归下载并发数（默认 4）")
    sp.add_argument("--progress", action="store_true", help="终端显示进度")

    sp = add("put", "上传文件或目录", cmd_put)
    sp.add_argument("local", help="本地文件或目录")
    sp.add_argument("uri", help="oss://<bucket>/<key> 或 oss://<bucket>/<prefix>/")
    sp.add_argument("--jobs", type=int, default=4, help="目录上传并发数（默认 4）")
    sp.add_argument("--progress", action="store_true", help="终端显示进度")

    sp = add("mkdir", "创建目录标记对象", cmd_mkdir)
    sp.add_argument("uri", help="oss://<bucket>/<prefix>/")

    sp = add("rm", "删除对象或前缀（默认预演，需 --yes 才真删）", cmd_rm)
    sp.add_argument("uri", help="oss://<bucket>/<key> 或 oss://<bucket>/<prefix>/")
    sp.add_argument("--recursive", "-r", action="store_true", help="递归删除前缀下所有对象")
    sp.add_argument("--yes", "-y", action="store_true", help="确认执行删除")

    sp = add("url", "生成临时签名下载链接", cmd_url)
    sp.add_argument("uri", help="oss://<bucket>/<key>")
    sp.add_argument("--expires", type=int, default=3600, help="有效期秒数（默认 3600）")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 2
    cred = load_credentials()
    if not cred["ak"] or not cred["sk"]:
        hint = f"未找到凭证：请设置环境变量 OSS_ACCESS_KEY_ID / OSS_ACCESS_KEY_SECRET，或写入 {cred['cred_file']}（chmod 600）"
        die(hint, 2)
    client = OSSClient(cred, endpoint_override=args.endpoint, internal=args.internal, timeout=args.timeout)
    try:
        return args.func(client, args)
    except OSSError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
