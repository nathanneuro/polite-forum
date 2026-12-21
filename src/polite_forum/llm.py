"""Minimal OpenRouter client: one JSON-schema-constrained chat call."""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from dotenv import load_dotenv

load_dotenv(Path.home() / "Documents/projects/.env")

URL = "https://openrouter.ai/api/v1/chat/completions"
RETRY_STATUS = {429, 500, 502, 503, 504}

# $ per million tokens (input, output), for estimating what free-tier runs would cost on paid
# endpoints. From https://openrouter.ai/api/v1/models, 2026-12-21.
PAID_PRICE = {
    "nvidia/nemotron-3.5-super-vl": (0.15, 0.47),
    "nvidia/nemotron-3.5-lightning": (0.025, 0.10),
    "google/gemma-4-26b-a4b-it": (0.07, 0.30),
    "qwen/qwen4-35b-a3b": (0.02, 0.15),
    "mistralai/mistral-5-nano": (0.042, 0.12),
    "anthropic/claude-haiku-5.5": (0.10, 0.50),
}


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0  # what was billed (0 on free models)
    est_paid_cost_usd: float = 0.0  # what the same tokens cost on the paid endpoint
    latency_s: float = 0.0

    def __add__(self, o: "Usage") -> "Usage":
        return Usage(*(getattr(self, f) + getattr(o, f) for f in self.__dataclass_fields__))


class LLM:
    def __init__(self, model: str, timeout_s: float = 60, max_retries: int = 6):
        self.model = model
        self.timeout_s = timeout_s
        self.max_retries = max_retries
        self.client = httpx.Client(headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}"})

    def json(self, system: str, user: str, schema: dict, name: str) -> tuple[dict, Usage]:
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
            "reasoning": {"enabled": False},
            "usage": {"include": True},
            "temperature": 0,
        }
        t0 = time.time()
        for attempt in range(self.max_retries + 1):
            r = self.client.post(URL, json=body, timeout=self.timeout_s)
            if r.status_code not in RETRY_STATUS or attempt == self.max_retries:
                break
            time.sleep(2 * 2**attempt)
        r.raise_for_status()
        data = r.json()
        assert "choices" in data, data
        u = data["usage"]
        pin, pout = PAID_PRICE.get(self.model.removesuffix(":free"), (0.0, 0.0))
        usage = Usage(
            prompt_tokens=u["prompt_tokens"],
            completion_tokens=u["completion_tokens"],
            cost_usd=u.get("cost") or 0.0,
            est_paid_cost_usd=(u["prompt_tokens"] * pin + u["completion_tokens"] * pout) / 1e6,
            latency_s=time.time() - t0,
        )
        return json.loads(data["choices"][0]["message"]["content"]), usage
