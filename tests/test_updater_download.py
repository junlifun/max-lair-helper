# -*- coding: utf-8 -*-
"""在线下载的隔离测试：只访问本机临时 HTTP 服务，不安装、不联网。"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import updater as updater_mod
from core.updater import Updater, UpdateCancelled


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):  # noqa: D401
        pass


class _LocalServer:
    def __init__(self, responder):
        outer = self
        self.requests: list[dict] = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                rec = {"path": self.path, "range": self.headers.get("Range")}
                outer.requests.append(rec)
                try:
                    responder(self, rec, len(outer.requests) - 1)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def log_message(self, fmt, *args):
                pass

        self.httpd = _QuietServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/update.bin"
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _asset(url: str, payload: bytes, name: str = "MaxLairHelper-test-Update.zip") -> dict:
    return {"url": url, "name": name, "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest()}


def _part_paths(root: Path, name: str) -> tuple[Path, Path, Path]:
    tmp = root / name
    part = tmp.with_suffix(tmp.suffix + ".part")
    return tmp, part, Path(str(part) + ".meta.json")


def _seed_partial(root: Path, url: str, payload: bytes, keep: int,
                  name: str = "MaxLairHelper-test-Update.zip") -> None:
    root.mkdir(parents=True, exist_ok=True)
    tmp, part, meta = _part_paths(root, name)
    asset = _asset(url, payload, name)
    part.write_bytes(payload[:keep])
    meta.write_text(json.dumps({
        "url": url, "name": name, "size": asset["size"], "sha256": asset["sha256"],
    }, ensure_ascii=False), encoding="utf-8")


class DownloadBehaviorTests(unittest.TestCase):
    def test_resume_with_valid_range(self):
        payload = bytes(range(256)) * 300
        cut = 12345

        def responder(h, rec, _idx):
            self.assertEqual(rec["range"], f"bytes={cut}-")
            h.send_response(206)
            h.send_header("Content-Range", f"bytes {cut}-{len(payload) - 1}/{len(payload)}")
            h.send_header("Content-Length", str(len(payload) - cut))
            h.end_headers()
            h.wfile.write(payload[cut:])

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4):
            root = Path(td)
            _seed_partial(root, server.url, payload, cut)
            up = Updater("0.4.11-v1")
            up._download_dir = root
            out = up._download(_asset(server.url, payload))
            self.assertEqual(out.read_bytes(), payload)
            tmp, part, meta = _part_paths(root, "MaxLairHelper-test-Update.zip")
            self.assertTrue(tmp.is_file())
            self.assertFalse(part.exists())
            self.assertFalse(meta.exists())
            self.assertEqual(up.status()["progress"], 100)
            self.assertEqual(up.status()["resumed_from"], cut)
            self.assertEqual(len(server.requests), 1)

    def test_interrupted_body_retries_with_range_from_saved_part(self):
        payload = bytes(range(256)) * 4000
        first_drop = 300000

        def responder(h, rec, idx):
            rng = rec["range"]
            if idx == 0:
                h.send_response(200)
                h.send_header("Content-Length", str(len(payload)))
                h.end_headers()
                h.wfile.write(payload[:first_drop])
                h.wfile.flush()
                h.close_connection = True
                return
            self.assertTrue(rng and rng.startswith("bytes="))
            start = int(rng.split("=", 1)[1].split("-", 1)[0])
            h.send_response(206)
            h.send_header("Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}")
            h.send_header("Content-Length", str(len(payload) - start))
            h.end_headers()
            h.wfile.write(payload[start:])

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4):
            up = Updater("0.4.11-v1")
            up._download_dir = Path(td)
            out = up._download(_asset(server.url, payload))
            self.assertEqual(out.read_bytes(), payload)
            self.assertGreaterEqual(len(server.requests), 2)
            self.assertIsNone(server.requests[0]["range"])
            start = int(server.requests[1]["range"].split("=", 1)[1].split("-", 1)[0])
            self.assertGreater(start, 0)
            self.assertEqual(up.status()["attempt"], 2)

    def test_server_ignoring_range_restarts_from_zero(self):
        payload = b"new-version-data-" * 5000
        cut = 9000

        def responder(h, _rec, _idx):
            h.send_response(200)
            h.send_header("Content-Length", str(len(payload)))
            h.end_headers()
            h.wfile.write(payload)

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server:
            root = Path(td)
            _seed_partial(root, server.url, payload, cut)
            up = Updater("0.4.11-v1")
            up._download_dir = root
            out = up._download(_asset(server.url, payload))
            self.assertEqual(out.read_bytes(), payload)
            self.assertEqual(server.requests[0]["range"], f"bytes={cut}-")
            self.assertEqual(up.status()["resumed_from"], 0)

    def test_bad_content_range_is_discarded_then_fresh_download(self):
        payload = b"range-check-" * 4000
        cut = 7777

        def responder(h, rec, _idx):
            if rec["range"]:
                # 客户端本地偏移是 cut，但服务器谎报从 0 开始，绝不能追加。
                h.send_response(206)
                h.send_header("Content-Range", f"bytes 0-{len(payload) - 1}/{len(payload)}")
                h.send_header("Content-Length", str(len(payload)))
                h.end_headers()
                h.wfile.write(payload)
            else:
                h.send_response(200)
                h.send_header("Content-Length", str(len(payload)))
                h.end_headers()
                h.wfile.write(payload)

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4):
            root = Path(td)
            _seed_partial(root, server.url, payload, cut)
            up = Updater("0.4.11-v1")
            up._download_dir = root
            out = up._download(_asset(server.url, payload))
            self.assertEqual(out.read_bytes(), payload)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(server.requests[0]["range"], f"bytes={cut}-")
            self.assertIsNone(server.requests[1]["range"])
            self.assertEqual(up.status()["attempt"], 2)

    def test_transient_http_error_is_retried(self):
        payload = b"retry-me-" * 3000

        def responder(h, _rec, idx):
            if idx == 0:
                h.send_response(503)
                h.send_header("Content-Length", "0")
                h.end_headers()
                return
            h.send_response(200)
            h.send_header("Content-Length", str(len(payload)))
            h.end_headers()
            h.wfile.write(payload)

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4):
            up = Updater("0.4.11-v1", log=lambda *a, **k: None)
            up._download_dir = Path(td)
            out = up._download(_asset(server.url, payload))
            self.assertEqual(out.read_bytes(), payload)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(up.status()["attempt"], 2)

    def test_sha_mismatch_discards_and_retries_fresh(self):
        good = b"good-payload-" * 2500
        bad = b"evil-payload-" * 2500
        self.assertEqual(len(good), len(bad))

        def responder(h, _rec, idx):
            data = bad if idx == 0 else good
            h.send_response(200)
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            h.wfile.write(data)

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4):
            root = Path(td)
            up = Updater("0.4.11-v1")
            up._download_dir = root
            out = up._download(_asset(server.url, good))
            self.assertEqual(out.read_bytes(), good)
            self.assertEqual(len(server.requests), 2)
            self.assertIsNone(server.requests[1]["range"])
            self.assertEqual(up.status()["attempt"], 2)

    def test_sha_mismatch_exhausts_retries_and_removes_bad_file(self):
        good = b"expected-data-" * 2000
        bad = b"corrupted-data" * 2000
        # 让两份长度相同，进入哈希校验而不是大小校验分支。
        good = good[:len(bad)]

        def responder(h, _rec, _idx):
            h.send_response(200)
            h.send_header("Content-Length", str(len(bad)))
            h.end_headers()
            h.wfile.write(bad)

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (0.01,) * 4), \
                mock.patch.object(updater_mod, "DOWNLOAD_MAX_ATTEMPTS", 2):
            root = Path(td)
            up = Updater("0.4.11-v1")
            up._download_dir = root
            with self.assertRaises(RuntimeError) as ctx:
                up._download(_asset(server.url, good))
            self.assertIn("SHA256", str(ctx.exception))
            self.assertIn("2", str(ctx.exception))
            self.assertEqual(len(server.requests), 2)
            tmp, part, meta = _part_paths(root, "MaxLairHelper-test-Update.zip")
            self.assertFalse(tmp.exists())
            self.assertFalse(part.exists())
            self.assertFalse(meta.exists())

    def test_permanent_404_is_not_retried(self):
        payload = b"not-found"

        def responder(h, _rec, _idx):
            h.send_response(404)
            h.send_header("Content-Length", "0")
            h.end_headers()

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server:
            up = Updater("0.4.11-v1")
            up._download_dir = Path(td)
            with self.assertRaises(Exception):
                up._download(_asset(server.url, payload))
            self.assertEqual(len(server.requests), 1)


class PauseCancelTests(unittest.TestCase):
    def test_pause_freezes_retry_then_resume_and_cancel(self):
        payload = b"backoff-test"

        def responder(h, _rec, _idx):
            h.send_response(503)
            h.send_header("Content-Length", "0")
            h.end_headers()

        with tempfile.TemporaryDirectory() as td, _LocalServer(responder) as server, \
                mock.patch.object(updater_mod, "DOWNLOAD_BACKOFF_SECONDS", (1.0,) * 4):
            up = Updater("0.4.11-v1")
            up._download_dir = Path(td)
            up._state["status"] = "downloading"
            errors: list[BaseException] = []

            def worker():
                try:
                    up._download(_asset(server.url, payload))
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            thread = threading.Thread(target=worker, daemon=True)
            up._worker = thread
            thread.start()
            deadline = time.time() + 4
            while time.time() < deadline and not (server.requests and up.status().get("retry_wait")):
                time.sleep(0.01)
            self.assertEqual(len(server.requests), 1)
            paused = up.pause()
            self.assertTrue(paused["ok"], paused)
            time.sleep(0.3)
            self.assertEqual(up.status()["status"], "paused")
            self.assertEqual(len(server.requests), 1)
            resumed = up.resume()
            self.assertTrue(resumed["ok"], resumed)
            deadline = time.time() + 4
            while time.time() < deadline and len(server.requests) < 2:
                time.sleep(0.01)
            self.assertGreaterEqual(len(server.requests), 2)
            deadline = time.time() + 2
            while time.time() < deadline and not up.status().get("retry_wait"):
                time.sleep(0.01)
            cancelled = up.cancel()
            self.assertTrue(cancelled["ok"], cancelled)
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive(), "取消应该叫醒重试等待并结束下载线程")
            self.assertEqual(len(errors), 1)
            self.assertIsInstance(errors[0], UpdateCancelled)


class WorkerStateTests(unittest.TestCase):
    def test_worker_cancel_keeps_available_state(self):
        up = Updater("0.4.11-v1")
        up._state.update({"status": "downloading", "attempt": 2, "retry_wait": 4})
        with mock.patch.object(up, "_download", side_effect=UpdateCancelled()):
            up._run_install({}, "full")
        st = up.status()
        self.assertEqual(st["status"], "available")
        self.assertEqual(st["error"], "")
        self.assertEqual(st["attempt"], 0)
        self.assertEqual(st["retry_wait"], 0)

    def test_worker_failure_uses_readable_error(self):
        logs: list[tuple] = []
        up = Updater("0.4.11-v1", log=lambda *a, **k: logs.append(a))
        up._state.update({"status": "downloading", "progress": 42})
        with mock.patch.object(up, "_download", side_effect=TimeoutError("timed out")):
            up._run_install({}, "full")
        st = up.status()
        self.assertEqual(st["status"], "error")
        self.assertIn("连接 GitHub 超时", st["error"])
        self.assertNotIn("read operation", st["error"])
        self.assertTrue(logs)


if __name__ == "__main__":
    unittest.main(verbosity=2)
