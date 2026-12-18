"""Lokales Modell als KI-Anbieter (Ollama, LM Studio, llama.cpp, vLLM …).

Jeder Server mit OpenAI-kompatibler Chat-Schnittstelle (`/v1/chat/completions`)
passt. Es braucht keinen Schlüssel und kein Konto; die Daten verlassen den
Rechner nicht. Adresse: `ai_lokal_base_url` (Betriebskonfiguration), das Modell
steht wie bei jedem Anbieter in der Konfiguration (z. B. `chat_model`).

Ein optionaler Schlüssel kommt aus `LOKAL_KEY` — nur für Server, die einen
verlangen. Die Antwort-Verarbeitung ist die des APIMaster-Adapters: dasselbe
Protokoll.
"""
from __future__ import annotations

import os

from ... import config
from ..http import api_request
from .apimaster import APIMasterProvider


class LokalProvider(APIMasterProvider):
    name = "lokal"
    display_name = "Lokales Modell"
    secret_env = "LOKAL_KEY"          # optional

    def __init__(self, timeout: float | None = None) -> None:
        super().__init__(timeout=timeout)
        self.base_url = (config.ops().ai_lokal_base_url or "").rstrip("/")

    def _api(self, method: str, path: str, payload: dict | None = None) -> dict:
        schluessel = os.environ.get(self.secret_env, "")
        kopf = {"Authorization": f"Bearer {schluessel}"} if schluessel else {}
        return api_request(self.display_name, method, self.base_url, path,
                           headers=kopf, payload=payload, timeout=self.timeout_s)
