"""DeepSeek client: builds the request, calls the API and parses the JSON answer.

Nothing supplier-specific lives here. The selected profile supplies its own instructions and
JSON schema, which are appended to the generic copying rules below.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from invoice_extractor.errors import LLMError
from invoice_extractor.models import RawInvoice

if TYPE_CHECKING:
    from invoice_extractor.profiles.base import InvoiceProfile

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
# Non-thinking answers for a 3-page invoice are about 6k tokens. The API default is 8K, which
# is too close for long invoices.
DEFAULT_MAX_TOKENS = 16384
# Thinking tokens count toward max_tokens, so thinking mode needs far more room.
DEFAULT_MAX_TOKENS_WITH_THINKING = 65536
REQUEST_TIMEOUT_SECONDS = 300

FINISH_REASON_TRUNCATED = "length"

GENERIC_RULES = """\
You copy data out of supplier invoice text into JSON. The text was extracted from a PDF with
its column layout preserved. Pages are separated by lines like "===== PAGE 2 =====".

Rules:
1. COPY values verbatim, character for character, exactly as printed. Keep leading zeros,
   trailing zeros, decimal places and minus signs. Never round, reformat or convert anything.
2. NEVER calculate. Do not add, multiply, divide or work out GST. If a value is not printed,
   use an empty string "".
3. Every value is a JSON string, including numbers.
4. Keep EVERY item line from EVERY page, in the order printed. Do not skip, merge or
   de-duplicate lines, even if two lines look the same.
5. Skip repeated page headers, column headings, page footers, notices, sub-total rows and
   carton/zone summaries. They are not items.
6. If an item's description wraps onto the next line (that line has only words and no
   numbers), join it to the item's description with a single space.
7. Non-stock charges (freight, delivery, handling or service fees) go in "charges", not
   "lines".
8. Answer with ONE JSON object only, with no markdown and no comments.
"""


@dataclass(frozen=True)
class LLMSettings:
    """Connection and generation settings, normally read from the environment."""

    api_key: str
    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_MAX_TOKENS
    thinking: bool = False

    @classmethod
    def from_environment(cls, thinking: bool = False, max_tokens: int | None = None) -> LLMSettings:
        """Read DEEPSEEK_API_KEY, DEEPSEEK_MODEL and DEEPSEEK_MAX_TOKENS (after load_dotenv)."""
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise LLMError(
                "No DeepSeek API key found. Put DEEPSEEK_API_KEY=... in the .env file "
                "(see .env.example)."
            )
        model = os.environ.get("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL
        resolved_max_tokens = resolve_max_tokens(max_tokens, thinking)
        return cls(api_key=api_key, model=model, max_tokens=resolved_max_tokens, thinking=thinking)


def resolve_max_tokens(explicit_value: int | None, thinking: bool) -> int:
    """Priority: explicit argument, then DEEPSEEK_MAX_TOKENS, then the default for the mode."""
    if explicit_value is not None:
        return explicit_value
    from_environment = os.environ.get("DEEPSEEK_MAX_TOKENS", "").strip()
    if from_environment:
        return int(from_environment)
    if thinking:
        return DEFAULT_MAX_TOKENS_WITH_THINKING
    return DEFAULT_MAX_TOKENS


class InvoiceReader(Protocol):
    """Anything that can turn invoice text into a RawInvoice. Tests use a fake."""

    def extract(self, invoice_text: str, profile: InvoiceProfile) -> RawInvoice:
        """Copy the invoice text into a RawInvoice using the profile's instructions."""
        ...


def build_system_prompt(profile: InvoiceProfile) -> str:
    """Generic rules + the profile's own instructions + its JSON schema."""
    schema_text = json.dumps(profile.json_schema, indent=2)
    return (
        f"{GENERIC_RULES}\n"
        f"Supplier-specific instructions ({profile.display_name}):\n"
        f"{profile.prompt_instructions.strip()}\n\n"
        f"Return JSON with exactly this structure:\n{schema_text}\n"
    )


def build_messages(invoice_text: str, profile: InvoiceProfile) -> list[dict[str, str]]:
    """The chat messages sent to DeepSeek."""
    user_message = f"Copy this invoice into JSON.\n\n{invoice_text}"
    return [
        {"role": "system", "content": build_system_prompt(profile)},
        {"role": "user", "content": user_message},
    ]


def parse_json_answer(content: str | None) -> dict[str, Any]:
    """Parse the model's answer. Strips a ```json fence in case the model added one anyway."""
    if content is None or content.strip() == "":
        # DeepSeek's JSON mode blanks out output it cannot parse as JSON.
        raise LLMError("DeepSeek returned an empty answer. Try again, or use --thinking.")

    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[len("json") :]

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise LLMError("DeepSeek's answer was not valid JSON. Try again.") from error
    if not isinstance(parsed, dict):
        raise LLMError("DeepSeek's answer was JSON but not an object. Try again.")
    return parsed


def is_response_format_rejection(error: Exception) -> bool:
    """True if the API refused the request because of the response_format parameter."""
    message = str(error).lower()
    return "response_format" in message or "json_object" in message


class DeepSeekClient:
    """Calls DeepSeek through its OpenAI-compatible API."""

    def __init__(self, settings: LLMSettings, openai_client: Any | None = None) -> None:
        self.settings = settings
        if openai_client is None:
            # Imported lazily so tests and local-reader invoices work without network setup.
            from openai import OpenAI

            openai_client = OpenAI(
                api_key=settings.api_key,
                base_url=DEEPSEEK_BASE_URL,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
        self.openai_client = openai_client

    def build_request(self, invoice_text: str, profile: InvoiceProfile) -> dict[str, Any]:
        """Keyword arguments for chat.completions.create()."""
        thinking_type = "enabled" if self.settings.thinking else "disabled"
        request: dict[str, Any] = {
            "model": self.settings.model,
            "messages": build_messages(invoice_text, profile),
            "max_tokens": self.settings.max_tokens,
            "response_format": {"type": "json_object"},
            "extra_body": {"thinking": {"type": thinking_type}},
        }
        if not self.settings.thinking:
            # DeepSeek ignores temperature in thinking mode, so only send it when it applies.
            request["temperature"] = 0
        return request

    def call_api(self, request: dict[str, Any]) -> Any:
        """Send the request. If JSON mode is rejected, retry once without it."""
        from openai import OpenAIError

        try:
            return self.openai_client.chat.completions.create(**request)
        except OpenAIError as error:
            if not is_response_format_rejection(error):
                raise LLMError(f"DeepSeek request failed: {error}") from error

        retry_request = dict(request)
        retry_request.pop("response_format", None)
        try:
            return self.openai_client.chat.completions.create(**retry_request)
        except OpenAIError as error:
            raise LLMError(f"DeepSeek request failed: {error}") from error

    def extract(self, invoice_text: str, profile: InvoiceProfile) -> RawInvoice:
        """Send the invoice text and return the copied data as a RawInvoice."""
        request = self.build_request(invoice_text, profile)
        response = self.call_api(request)

        choice = response.choices[0]
        if choice.finish_reason == FINISH_REASON_TRUNCATED:
            raise LLMError(
                "DeepSeek's answer was cut off because the invoice is too long for the token "
                f"limit ({self.settings.max_tokens}). Raise DEEPSEEK_MAX_TOKENS in .env and "
                "try again."
            )
        data = parse_json_answer(choice.message.content)
        return RawInvoice.from_dict(data)
