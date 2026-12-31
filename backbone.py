import logging
import os
from typing import Optional

from dotenv import load_dotenv
from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    Groq,
    GroqError,
    RateLimitError,
)

load_dotenv()

logger = logging.getLogger(__name__)

MODEL_NAME = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
client: Optional[Groq] = None


def get_client() -> Groq:
    """Lazily initialize and return the Groq client."""
    global client
    if client is not None:
        return client

    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError("GROQ_API_KEY environment variable is not set.")

    client = Groq(api_key=api_key)
    return client


def call_llm(system_prompt: str, user_message: str, temperature: float) -> str:
    """Call Groq chat completions with graceful error and rate-limit handling."""
    try:
        active_client = get_client()
        model = os.environ.get("GROQ_MODEL") or MODEL_NAME
        chat_completion = active_client.chat.completions.create(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
            model=model,
            temperature=temperature,
        )
    except RateLimitError as exc:
        logger.warning("Groq rate limit exceeded: %s", exc)
        return f"[LLM Error] RateLimitError: {exc}"
    except (APITimeoutError, APIConnectionError, APIStatusError, APIError, GroqError) as exc:
        logger.error("Groq API error (%s): %s", type(exc).__name__, exc)
        return f"[LLM Error] {type(exc).__name__}: {exc}"
    except ValueError as exc:
        logger.error("Groq configuration error: %s", exc)
        return f"[LLM Error] Exception: {exc}"
    except Exception as exc:
        logger.exception("Unexpected error during LLM call: %s", exc)
        return f"[LLM Error] {type(exc).__name__}: {exc}"

    choices = getattr(chat_completion, "choices", None)
    if not choices:
        return ""

    content = getattr(choices[0].message, "content", None)
    return content if isinstance(content, str) else ""
