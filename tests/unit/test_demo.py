from __future__ import annotations

import json
import sys

import httpx
import pytest
import respx

from esnaf.adapters.llm_fake import FakeLLM
from esnaf.entrypoints.demo import DemoChat, pick_guided_mode, sohbet_dongusu, start_server

BASE = "http://vllm.test/v1"


def test_demo_chat_books_and_shows_tool_steps():
    c = DemoChat(FakeLLM())
    c.yaz("pazartesi saç kesimi için yer var mı")
    c.yaz("17:00 olsun")
    c.yaz("Ahmet Yılmaz")
    t = c.yaz("evet")
    text = str(t)
    assert text.startswith("bot> Randevunuz oluşturuldu")
    assert "[araç çağrısı] book_slot" in text and "[RANDEVU OLUŞTU" in text
    assert len(c.randevular()) == 1
    # ayrıntı kapalıyken sadece cevap
    assert c.yaz("teşekkürler", ayrinti=False).trace == []


def test_invalid_model_output_is_shown_and_falls_back():
    class Broken:
        def complete(self, prompt: str) -> str:
            return "Merhaba, size nasıl yardımcı olabilirim?"

    t = DemoChat(Broken()).yaz("merhaba")
    text = str(t)
    assert "geçersiz model çıktısı" in text and "DEVREDİLDİ" in text


def test_loop_commands(monkeypatch, capsys):
    lines = iter(["merhaba", "yeni", "randevular", ""])
    monkeypatch.setattr("builtins.input", lambda _p="": next(lines))
    sohbet_dongusu(DemoChat(FakeLLM()))
    out = capsys.readouterr().out
    assert "bot> Merhaba" in out and "yeni müşteri" in out and "henüz randevu yok" in out and "Sohbet bitti" in out


@respx.mock
def test_pick_guided_mode_skips_silently_ignored_field():
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "structured_outputs" in body:  # bu sunucu yeni alanı tanımıyor, yok sayıyor
            return httpx.Response(200, json={"choices": [{"text": "Tabii, işte bir şiir..."}]})
        assert "guided_json" in body
        return httpx.Response(200, json={"choices": [{"text": '{"type": "reply", "text": "Şiir yazamam."}'}]})

    respx.post(f"{BASE}/completions").mock(side_effect=handler)
    assert pick_guided_mode(BASE, "esnaf") == "guided_json"


@respx.mock
def test_pick_guided_mode_none_when_nothing_works():
    respx.post(f"{BASE}/completions").mock(return_value=httpx.Response(400))
    assert pick_guided_mode(BASE, "esnaf") is None


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


SERVER = """
import http.server, json, sys, time
time.sleep(1)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"data": [{"id": "esnaf"}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(body)
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


def test_start_server_waits_until_ready(tmp_path, capsys):
    port = _free_port()
    proc = start_server([sys.executable, "-c", SERVER, str(port)], tmp_path / "log.txt",
                        f"http://127.0.0.1:{port}/v1", timeout_s=20, poll_s=0.3)
    try:
        assert "HAZIR" in capsys.readouterr().out
    finally:
        proc.terminate()


def test_start_server_reports_crash_with_log_tail(tmp_path):
    cmd = [sys.executable, "-c", "import sys; print('CUDA out of memory'); sys.exit(3)"]
    with pytest.raises(RuntimeError, match="(?s)çıkış kodu 3.*CUDA out of memory"):
        start_server(cmd, tmp_path / "log.txt", "http://127.0.0.1:9/v1", timeout_s=20, poll_s=0.3)
