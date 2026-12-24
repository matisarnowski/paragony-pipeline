"""Warstwa abstrakcji dostawców LLM (Google Gemini, OpenAI-compatible/OpenRouter/Ollama, Anthropic)."""

from __future__ import annotations

import base64
import io
import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx

from .config import LLMProviderConfig
from .schemas import ExtractedReceipt

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - bezpieczny fallback na urządzeniach bez Pillow
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]


@dataclass(frozen=True)
class PreparedMedia:
    """Przygotowana zawartość pliku paragonu do wysyłki do wybranego dostawcy."""

    filename: str
    mime_type: str
    data: bytes
    extracted_pdf_text: Optional[str] = None


def _extract_pdf_text(raw_bytes: bytes) -> Optional[str]:
    """Wyciąga osadzony tekst z e-paragonu PDF przy pomocy czysto-pythonowego pypdf."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return None

    try:
        reader = PdfReader(io.BytesIO(raw_bytes))
        chunks: list[str] = []
        for page in reader.pages:
            txt = (page.extract_text() or "").strip()
            if txt:
                chunks.append(txt)
        joined = "\n\n".join(chunks).strip()
        return joined or None
    except Exception:
        return None


def _prepare_image_bytes(path: Path) -> tuple[str, bytes]:
    ext = path.suffix.lower()
    raw_bytes = path.read_bytes()
    mime = "image/png" if ext == ".png" else "image/jpeg"

    if Image is not None and ImageOps is not None:
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                exif = img.getexif()
                orientation = exif.get(274, 1) if exif else 1
                if orientation != 1:
                    transposed = ImageOps.exif_transpose(img)
                    buf = io.BytesIO()
                    if ext == ".png":
                        transposed.save(buf, format="PNG")
                    else:
                        if transposed.mode not in ("RGB", "L"):
                            transposed = transposed.convert("RGB")
                        transposed.save(buf, format="JPEG", quality=92)
                    return mime, buf.getvalue()
        except Exception:
            pass

    return mime, raw_bytes


def prepare_media_payload(path: Path) -> PreparedMedia:
    """Przygotowuje obraz lub PDF bez zależności od ciężkich bibliotek C (kompatybilne z Androidem)."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        raw = path.read_bytes()
        return PreparedMedia(
            filename=path.name,
            mime_type="application/pdf",
            data=raw,
            extracted_pdf_text=_extract_pdf_text(raw),
        )
    if ext in {".png", ".jpg", ".jpeg"}:
        mime, data = _prepare_image_bytes(path)
        return PreparedMedia(filename=path.name, mime_type=mime, data=data)
    raise ValueError(f"Nieobsługiwane rozszerzenie pliku: {path.suffix}")


def _strip_markdown_fences(text: str) -> str:
    cleaned = text.strip()
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?```$", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return cleaned


def _parse_json_receipt(raw_text: str) -> ExtractedReceipt:
    cleaned = _strip_markdown_fences(raw_text)
    try:
        return ExtractedReceipt.model_validate_json(cleaned)
    except Exception:
        # Spróbuj wyłuskać pierwszy obiekt JSON otoczony komentarzem modelu
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            return ExtractedReceipt.model_validate_json(cleaned[start : end + 1])
        raise


def _schema_system_prompt() -> str:
    schema_json = json.dumps(ExtractedReceipt.model_json_schema(), ensure_ascii=False)
    return (
        "Zwracaj WYŁĄCZNIE poprawny obiekt JSON zgodny dokładnie z poniższym schematem JSON Schema. "
        "Nie dodawaj żadnego tekstu przed ani po JSON-ie.\n"
        f"Schemat JSON:\n{schema_json}"
    )


class BaseVisionProvider(ABC):
    """Wspólny interfejs dostawców multimodalnych do odczytu paragonów."""

    def __init__(self, config: LLMProviderConfig) -> None:
        self.config = config

    @property
    def provider_name(self) -> str:
        return self.config.normalized_provider()

    @property
    def model_name(self) -> str:
        return self.config.effective_model()

    @abstractmethod
    def extract_receipt(self, path: Path, prompt: str) -> ExtractedReceipt:
        """Wysyła paragon do modelu i zwraca zwalidowany obiekt `ExtractedReceipt`."""

    @abstractmethod
    def test_connection(self) -> str:
        """Sprawdza połączenie i klucz API krótkim zapytaniem testowym."""


class GeminiProvider(BaseVisionProvider):
    """Dostawca Google Gemini oparty o oficjalny SDK `google-genai`."""

    def __init__(
        self,
        config: LLMProviderConfig,
        client_factory: Optional[Callable[[], object]] = None,
    ) -> None:
        super().__init__(config)
        self._client_factory = client_factory
        self._client: Optional[object] = None

    def _get_client(self) -> object:
        if self._client is not None:
            return self._client
        if self._client_factory is not None:
            self._client = self._client_factory()
            return self._client
        from google import genai

        kwargs: dict[str, object] = {"api_key": self.config.api_key.strip()}
        base_url = self.config.effective_base_url()
        if base_url:
            kwargs["http_options"] = {"base_url": base_url}
        self._client = genai.Client(**kwargs)
        return self._client

    def extract_receipt(self, path: Path, prompt: str) -> ExtractedReceipt:
        from google.genai import types

        client = self._get_client()
        media = prepare_media_payload(path)
        part = types.Part.from_bytes(data=media.data, mime_type=media.mime_type)
        gen_config = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ExtractedReceipt,
            temperature=0.0,
        )
        response = client.models.generate_content(
            model=self.model_name,
            contents=[part, prompt],
            config=gen_config,
        )
        if getattr(response, "parsed", None) is not None:
            return ExtractedReceipt.model_validate(response.parsed)
        if getattr(response, "text", None):
            return _parse_json_receipt(response.text)
        raise ValueError("Model Gemini zwrócił pustą odpowiedź bez JSON.")

    def test_connection(self) -> str:
        client = self._get_client()
        response = client.models.generate_content(
            model=self.model_name,
            contents="Odpowiedz jednym słowem: OK",
        )
        reply = (getattr(response, "text", "") or "").strip() or "OK"
        return f"Połączenie z Gemini ({self.model_name}) działa: {reply[:40]}"


class OpenAICompatibleProvider(BaseVisionProvider):
    """Dostawca OpenAI / OpenRouter / lokalna Ollama przez REST API (`httpx`)."""

    def __init__(
        self,
        config: LLMProviderConfig,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        super().__init__(config)
        self._http_client = http_client

    def _endpoint_url(self) -> str:
        base = (self.config.effective_base_url() or "https://api.openai.com/v1").rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        api_key = self.config.api_key.strip()
        bearer = api_key if api_key else ("ollama" if self.config.is_local_endpoint() else "")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        if "openrouter.ai" in self._endpoint_url().lower():
            headers["HTTP-Referer"] = "https://paragony-pipeline.local"
            headers["X-Title"] = "Paragony Pipeline"
        return headers

    def _post_json(self, payload: dict[str, object], timeout: float = 120.0) -> dict[str, object]:
        url = self._endpoint_url()
        headers = self._headers()
        if self._http_client is not None:
            resp = self._http_client.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    @staticmethod
    def _extract_message_text(data: dict[str, object]) -> str:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("Odpowiedź API nie zawiera listy 'choices'.")
        message = choices[0].get("message", {})
        content = message.get("content", "")
        if isinstance(content, list):
            parts = [str(p.get("text", "")) for p in content if isinstance(p, dict)]
            return "\n".join(parts).strip()
        return str(content).strip()

    def _build_user_content(self, media: PreparedMedia, prompt: str, force_pdf_text: bool = False) -> list[dict[str, object]]:
        if media.mime_type == "application/pdf":
            is_cloud_pdf_host = any(h in self._endpoint_url().lower() for h in ("api.openai.com", "openrouter.ai"))
            if (force_pdf_text or not is_cloud_pdf_host) and media.extracted_pdf_text:
                return [
                    {
                        "type": "text",
                        "text": f"{prompt}\n\n--- TREŚĆ E-PARAGONU PDF ({media.filename}) ---\n{media.extracted_pdf_text}",
                    }
                ]
            b64 = base64.b64encode(media.data).decode("ascii")
            return [
                {"type": "text", "text": prompt},
                {
                    "type": "file",
                    "file": {
                        "filename": media.filename,
                        "file_data": f"data:application/pdf;base64,{b64}",
                    },
                },
            ]

        b64 = base64.b64encode(media.data).decode("ascii")
        return [
            {"type": "text", "text": prompt},
            {
                "type": "image_url",
                "image_url": {"url": f"data:{media.mime_type};base64,{b64}"},
            },
        ]

    def extract_receipt(self, path: Path, prompt: str) -> ExtractedReceipt:
        media = prepare_media_payload(path)
        sys_prompt = _schema_system_prompt()
        user_content = self._build_user_content(media, prompt, force_pdf_text=False)
        payload: dict[str, object] = {
            "model": self.model_name,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        try:
            data = self._post_json(payload)
        except httpx.HTTPStatusError as exc:
            # Jeśli PDF jako załącznik binarny nie jest wspierany przez endpoint, ponów z wyekstrahowanym tekstem pypdf
            if (
                exc.response.status_code == 400
                and media.mime_type == "application/pdf"
                and media.extracted_pdf_text
            ):
                payload["messages"] = [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": self._build_user_content(media, prompt, force_pdf_text=True)},
                ]
                data = self._post_json(payload)
            else:
                raise
        raw_text = self._extract_message_text(data)
        return _parse_json_receipt(raw_text)

    def test_connection(self) -> str:
        payload: dict[str, object] = {
            "model": self.model_name,
            "temperature": 0.0,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "Odpowiedz jednym słowem: OK"}],
        }
        data = self._post_json(payload, timeout=30.0)
        reply = self._extract_message_text(data) or "OK"
        return f"Połączenie z OpenAI-compatible ({self.model_name}) działa: {reply[:40]}"


class AnthropicProvider(BaseVisionProvider):
    """Dostawca Anthropic (Claude Messages API) przez `httpx` z tool_use Structured Outputs."""

    def __init__(
        self,
        config: LLMProviderConfig,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        super().__init__(config)
        self._http_client = http_client

    def _endpoint_url(self) -> str:
        base = (self.config.effective_base_url() or "https://api.anthropic.com").rstrip("/")
        if base.endswith("/v1/messages"):
            return base
        return f"{base}/v1/messages"

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.config.api_key.strip(),
            "anthropic-version": "2023-06-01",
        }

    def _post_json(self, payload: dict[str, object], timeout: float = 120.0) -> dict[str, object]:
        url = self._endpoint_url()
        headers = self._headers()
        if self._http_client is not None:
            resp = self._http_client.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        with httpx.Client(timeout=timeout) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    def extract_receipt(self, path: Path, prompt: str) -> ExtractedReceipt:
        media = prepare_media_payload(path)
        b64 = base64.b64encode(media.data).decode("ascii")

        if media.mime_type == "application/pdf":
            media_block: dict[str, object] = {
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": b64},
            }
        else:
            media_block = {
                "type": "image",
                "source": {"type": "base64", "media_type": media.mime_type, "data": b64},
            }

        payload: dict[str, object] = {
            "model": self.model_name,
            "max_tokens": 4096,
            "temperature": 0.0,
            "tools": [
                {
                    "name": "record_receipt",
                    "description": "Zapisuje ustrukturyzowane dane odczytane z paragonu.",
                    "input_schema": ExtractedReceipt.model_json_schema(),
                }
            ],
            "tool_choice": {"type": "tool", "name": "record_receipt"},
            "messages": [
                {
                    "role": "user",
                    "content": [media_block, {"type": "text", "text": prompt}],
                }
            ],
        }
        data = self._post_json(payload)
        content = data.get("content")
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "record_receipt":
                    return ExtractedReceipt.model_validate(block.get("input", {}))
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    return _parse_json_receipt(str(block.get("text", "")))
        raise ValueError("Odpowiedź Anthropic Claude nie zawiera poprawnych danych JSON paragonu.")

    def test_connection(self) -> str:
        payload: dict[str, object] = {
            "model": self.model_name,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": "Odpowiedz jednym słowem: OK"}],
        }
        data = self._post_json(payload, timeout=30.0)
        content = data.get("content")
        reply = "OK"
        if isinstance(content, list) and content and isinstance(content[0], dict):
            reply = str(content[0].get("text", "OK")).strip() or "OK"
        return f"Połączenie z Anthropic Claude ({self.model_name}) działa: {reply[:40]}"


def create_vision_provider(
    config: LLMProviderConfig,
    client_factory: Optional[Callable[[], object]] = None,
) -> BaseVisionProvider:
    """Tworzy obiekt dostawcy na podstawie konfiguracji BYOK."""
    provider = config.normalized_provider()
    if provider == "gemini":
        return GeminiProvider(config, client_factory=client_factory)
    if provider == "openai":
        return OpenAICompatibleProvider(config)
    if provider == "anthropic":
        return AnthropicProvider(config)
    raise ValueError(f"Nieobsługiwany dostawca LLM: {config.provider}")
