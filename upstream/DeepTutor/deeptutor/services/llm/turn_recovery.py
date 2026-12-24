"""Provider-failure recovery shared by the turn runtime and the LLM clients.

DeepSteam rule: a provider failure must never cost the learner their turn or
show them a raw provider error. This module is the single owner of

* classifying a failure (``transient`` / ``rejected`` / ``auth`` / ``quota`` /
  ``cancelled`` / ``other``) from an exception, an error code, an HTTP status
  or a message;
* the bounded recovery plan for a failed attempt (backoff for transient
  failures, one repaired retry for a rejected request);
* repairing an OpenAI-format request that a provider rejected (orphan or
  unanswered tool calls, empty or successive messages, images, oversized
  history, unsupported reasoning parameters);
* the calm, localized text a learner sees when every recovery failed.

It is pure standard library so the transport layers, the orchestrator and the
executor can share it without import cycles. Raw provider text belongs in the
server log only; nothing here returns it for display.
"""

from __future__ import annotations

import asyncio
import copy
from dataclasses import dataclass
import errno
import json
import os
import random
import re
from typing import Any

TRANSIENT = "transient"
REJECTED = "rejected"
AUTH = "auth"
QUOTA = "quota"
CANCELLED = "cancelled"
OTHER = "other"

#: Automatic retries of a transient failure inside one turn (attempts = 1 + this).
MAX_TRANSIENT_RETRIES = 3
#: Base backoff per transient retry, seconds. A small jitter is added. The last
#: one outlasts an overloaded service or a network that comes back after sleep.
TRANSIENT_BACKOFF = (1.0, 2.5, 10.0)
#: Providers count requests per minute, so a refused rate needs longer pauses:
#: together more than a minute, or a limit met at its start outlasts them all.
RATE_LIMIT_BACKOFF = (8.0, 25.0, 30.0)
#: A rejected request is repaired and retried exactly once.
MAX_REPAIR_RETRIES = 1
#: Hard ceiling on capability attempts for one turn.
MAX_ATTEMPTS = 4
#: How often the Host goes on with an answer that is longer than one message of the model.
MAX_CONTINUATIONS = 3
#: Total time one turn may spend recovering before it ends calmly: the
#: attempts in which the learner saw nothing plus the backoff between them.
#: Retry layers stack (client idle timeouts inside an attempt, then the turn's
#: own retries), so without a ceiling a dead provider keeps a learner waiting
#: for many minutes. Configurable; ``0`` or an invalid value uses the default.
RETRY_DEADLINE_ENV = "DEEPSTEAM_TURN_RETRY_DEADLINE_SECONDS"
DEFAULT_RETRY_DEADLINE_SECONDS = 240.0

_REJECT_STATUSES = frozenset({400, 404, 405, 409, 413, 415, 422})
_AUTH_STATUSES = frozenset({401, 403})
_TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504, 520, 522, 524, 529})

_TRANSIENT_CODES = frozenset(
    {
        "provider_transport",
        "provider_unavailable",
        "provider_error",
        "transport",
        "model_connection_interrupted",
        "model_unreachable",
        "execution_connection_interrupted",
        "execution_interrupted",
        "execution_turn_incomplete",
        # A previous Host task still occupied the conversation; the bridge
        # stops it, so the same request is admitted on a later attempt.
        "execution_conversation_busy",
        "econnreset",
        "etimedout",
        "econnrefused",
        "epipe",
        "model_overloaded",
        # The names of the Host's own library.
        "rate_limit",
        "server",
        "timeout",
        "empty_response",
        "server_shutdown",
        "worker_lost",
        "lease_lost",
        "coordination_unavailable",
    }
)
_REJECTED_CODES = frozenset(
    {
        "provider_rejected",
        "model_request_rejected",
        "invalid_request",
        "invalid_request_error",
        "rejected",
        "context_length_exceeded",
    }
)
_AUTH_CODES = frozenset(
    {
        "model_authentication_required",
        "account_sign_in_required",
        "provider_auth_required",
        "authentication_error",
        # The Host's names for a refused key or a missing sign-in.
        "auth",
        "invalid_credential",
        "account_token_invalid",
        "missing_credential",
    }
)
_QUOTA_CODES = frozenset(
    {
        "insufficient_quota",
        "insufficient_balance",
        "billing_hard_limit_reached",
        "quota",
        "account_quota",
    }
)

_AUTH_MARKERS = (
    "login expired",
    "sign in",
    "sign-in",
    "authentication required",
    "invalid api key",
    "incorrect api key",
    "api key is invalid",
    "unauthorized",
    "authentication_error",
    "invalid x-api-key",
    "signed out",
    # integration/model_failures.py; the Host passes on only its message.
    "account needs authorization",
)
#: An account with nothing left, or a plan that has ended, whatever the status says: Alibaba Cloud answers
#: with 400, Volcengine, SiliconFlow and most relays with 403, GLM with the 429 of a limit that passes.
#: The words are those of their error pages. The same as in integration/harness/model_failures.mjs.
_USED_UP = re.compile(
    r"insufficient[ _](?:user[ _])?(?:quota|balance|credits?|funds)|(?:balance|quota) is (?:insufficient|not enough)"
    r"|(?<!disk )quota exceeded|exceeded_current_quota|exceeded your current quota|requires billing|credit balance|a usage limit for this account"
    r"|overdue|arrear|in good standing|unpaid fees|free tier of the model has been exhausted"
    r"|key limit exceeded|set usage limit|budgetlimitexceeded|free-models-per-day"
    r"|欠费|余额不足|额度不足|额度已|额度失败|使用上限|套餐已|订阅套餐|公平使用策略"
    r"|usage[ _]limit (?:has been )?reached|limit exhausted|(?:subscription|package) has expired|plan does not yet include|fair usage policy"
)
#: With the status of a limit these mean the same. Elsewhere they are too common.
_OF_AN_ACCOUNT = re.compile(r"quota|balance|billing|余额")
_OF_A_DAY = re.compile(r"per[ -]?day|\b[rt]pd\b|daily|每日|每天")
#: Limits that pass by themselves although they speak of a quota: of requests at one time, of a minute
#: (Gemini), and of Alibaba Cloud, which has the sentence of OpenAI's empty account for it.
_PASSING = re.compile(
    r"concurren|simultaneous|并发|同时请求|per ?minute|每分钟"
    r"|(?<!free )(?<!hour )(?<!week )(?<!month )allocated quota exceeded"
    r"|current quota.*(?:aliyun|alibabacloud|qwencloud)",
    re.DOTALL,
)
_WAIT = re.compile(
    r"(?:retry|try again) (?:in|after) (?:(\d+)h)?(?:(\d+)m(?!s))?(?:(\d+(?:\.\d+)?) ?(ms|s)(?:ec(?:ond)?s?)?\b)?"
)
_STRONG_REJECT_MARKERS = (
    "invalid_request",
    "invalid request",
    "invalid_argument",
    "context_length_exceeded",
    "maximum context length",
    "context length",
    "context window",
    "prompt is too long",
    "too many tokens",
    "request too large",
    "payload too large",
    "must be followed by tool",
    "tool_call_id",
    "tool_calls",
    "role 'tool'",
    'role "tool"',
    "successive user or assistant",
    "consecutive",
    "does not support image",
    "image input",
    "invalid image",
    "image_url",
    "unrecognized request argument",
    "unknown parameter",
    "unsupported parameter",
    "extra inputs are not permitted",
    "unsupported value",
    "could not accept this request",
)
_TRANSIENT_MARKERS = (
    "timeout",
    "timed out",
    "temporarily unavailable",
    "overloaded",
    "server is busy",
    "connection reset",
    "connection error",
    "connection aborted",
    "connection refused",
    "connection closed",
    "connection failed",
    "connection was interrupted",
    "connecterror",
    "remote protocol",
    "remoteprotocolerror",
    "server disconnected",
    "peer closed",
    "incomplete chunked",
    "stream stalled",
    "stalled",
    "stream ended",
    "stream interrupted",
    "econnreset",
    "etimedout",
    "socket hang up",
    "bad gateway",
    "service unavailable",
    "gateway timeout",
    "internal server error",
    "server error",
    "rate limit",
    "rate_limit",
    "too many requests",
    "try again",
    "network",
    "unable to reach",
)
_RATE_LIMIT_MARKERS = (
    "rate limit",
    "rate_limit",
    "too many requests",
    # integration/model_failures.py
    "the model service is busy",
)
_TRANSIENT_TYPE_MARKERS = (
    "timeout",
    "connecterror",
    "connectionerror",
    "remoteprotocolerror",
    "readerror",
    "writeerror",
    "closeerror",
    "ssleoferror",
    "apiconnectionerror",
    "internalservererror",
    "serviceunavailable",
    "ratelimiterror",
    "providertransporterror",
)

_STATUS_PATTERNS = (
    re.compile(r"\bHTTP(?:/\d+(?:\.\d+)?)?\s+(?P<code>[1-5]\d{2})\b", re.IGNORECASE),
    re.compile(
        r"\b(?:error\s+code|http_status|status(?:\s+code)?|status_code)\s*[:=]\s*['\"]?"
        r"(?P<code>[1-5]\d{2})\b",
        re.IGNORECASE,
    ),
    re.compile(r"['\"](?:status|status_code|http_status)['\"]\s*:\s*['\"]?(?P<code>[1-5]\d{2})\b"),
    re.compile(
        r"^\s*(?:Error(?: calling LLM)?[: ]\s*)?(?P<code>[1-5]\d{2})\s+"
        r"(?:status code|Bad Request|Unauthorized|Forbidden|Not Found|Too Many Requests|"
        r"Payload Too Large|Unprocessable Entity|Internal Server Error|Bad Gateway|"
        r"Service Unavailable|Gateway Timeout)\b",
        re.IGNORECASE,
    ),
)


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def stated_wait(words: str) -> float | None:
    """Seconds that the text itself asks to wait: "Please retry in 34.2s", "try again after 26 seconds"."""
    for hours, minutes, number, unit in _WAIT.findall(words):
        if hours or minutes or number:
            seconds = float(number or 0) / (1000 if unit == "ms" else 1)
            return int(hours or 0) * 3600 + int(minutes or 0) * 60 + seconds
    return None


def is_used_up(words: str) -> bool:
    """Whether a refused account has to be topped up, or passes by itself (lower-case *words*).

    Gemini calls its limit per minute a quota too, and names a wait of half a
    minute even when the allowance of the day is used up. Only the name of the
    limit tells them apart; without a name, a stated wait does.
    """
    wait = stated_wait(words)
    if _OF_A_DAY.search(words):
        return wait is None or bool(_USED_UP.search(words) or _OF_AN_ACCOUNT.search(words))
    if _PASSING.search(words) or wait is not None:
        return False
    return bool(_USED_UP.search(words) or _OF_AN_ACCOUNT.search(words))


def names_used_up_account(words: str) -> bool:
    """Whether the text alone says so, without the status of a limit."""
    return bool(_USED_UP.search(words))


def is_empty_account(status: int | None, words: str) -> bool:
    """Whether a service refused because the account has nothing left (lower-case *words*)."""
    return status == 402 or (names_used_up_account(words) or status == 429) and is_used_up(words)


def exception_chain(exc: BaseException | None, limit: int = 8) -> list[BaseException]:
    chain: list[BaseException] = []
    current = exc
    while current is not None and len(chain) < limit and all(current is not seen for seen in chain):
        chain.append(current)
        current = current.__cause__ or current.__context__
    return chain


def failure_text(exc: BaseException | None) -> str:
    """Server-side diagnostic text of a whole exception chain (never for display)."""
    return " | ".join(
        f"{type(item).__name__}: {item}" for item in exception_chain(exc)
    )


def status_from_text(text: str) -> int | None:
    for pattern in _STATUS_PATTERNS:
        match = pattern.search(text or "")
        if match:
            value = match.group("code")
            try:
                code = int(value)
            except (TypeError, ValueError):
                continue
            if 100 <= code <= 599:
                return code
    return None


def status_code_of(exc: BaseException | None) -> int | None:
    for item in exception_chain(exc):
        response = getattr(item, "response", None)
        for value in (
            getattr(item, "status_code", None),
            getattr(item, "status", None),
            getattr(response, "status_code", None),
        ):
            if isinstance(value, bool):
                continue
            if isinstance(value, str) and value.strip().isdigit():
                value = int(value.strip())
            if isinstance(value, int) and 100 <= value <= 599:
                return value
    return None


def _code_kind(code: str) -> str | None:
    normalized = (code or "").strip().lower()
    if not normalized:
        return None
    if normalized in _AUTH_CODES:
        return AUTH
    if normalized in _QUOTA_CODES:
        return QUOTA
    if normalized == "model_rate_or_quota_limit":
        return None  # decided by the message: rate limit vs exhausted quota
    if normalized in _REJECTED_CODES:
        return REJECTED
    if normalized in _TRANSIENT_CODES:
        return TRANSIENT
    if normalized in {"cancelled", "canceled", "aborted"}:
        return CANCELLED
    return None


def classify_failure(
    exc: BaseException | None = None,
    *,
    text: str = "",
    code: str = "",
    status: int | None = None,
) -> str:
    """Return the recovery class of one failed attempt."""
    if exc is not None and isinstance(exc, asyncio.CancelledError):
        return CANCELLED
    words = " ".join(part for part in (text, failure_text(exc)) if part).lower()
    names = " ".join(type(item).__name__.lower() for item in exception_chain(exc))
    if not code and exc is not None:
        for item in exception_chain(exc):
            candidate = getattr(item, "error_code", None) or getattr(item, "code", None)
            if isinstance(candidate, str) and candidate:
                code = candidate
                break
    if status is None:
        status = status_code_of(exc) or status_from_text(words)

    if is_empty_account(status, words):
        return QUOTA
    if is_access_blocked(status, words):
        return REJECTED
    if status in _AUTH_STATUSES or any(marker in words for marker in _AUTH_MARKERS):
        return AUTH
    by_code = _code_kind(code)
    if by_code in (AUTH, QUOTA, CANCELLED):
        return by_code
    strong_reject = any(marker in words for marker in _STRONG_REJECT_MARKERS)
    if status in _REJECT_STATUSES:
        return REJECTED
    if status in _TRANSIENT_STATUSES:
        # Some gateways wrap a provider 400 in a 502 ("Error code: 502 ...
        # INVALID_REQUEST"). Resending the same body cannot fix that one.
        return REJECTED if strong_reject and status != 429 else TRANSIENT
    if by_code is not None:
        return by_code
    if strong_reject:
        return REJECTED
    if isinstance(exc, (TimeoutError, ConnectionError)) or any(
        marker in names for marker in _TRANSIENT_TYPE_MARKERS
    ):
        return TRANSIENT
    if any(marker in words for marker in _TRANSIENT_MARKERS):
        return TRANSIENT
    if exc is not None and getattr(exc, "retryable", None) is True:
        return TRANSIENT
    return OTHER


def is_rejected_request(exc: BaseException | None, text: str = "") -> bool:
    return classify_failure(exc, text=text) == REJECTED


# ---------------------------------------------------------------------------
# Recovery plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RecoveryPlan:
    delay: float
    repair: bool = False
    reason: str = ""


@dataclass
class RecoveryBudget:
    attempts: int = 1
    transient_retries: int = 0
    repair_retries: int = 0
    other_retries: int = 0
    continuations: int = 0


def is_rate_limited(*, text: str = "", code: str = "") -> bool:
    """Whether the provider refused the request rate, not the request itself."""
    words = (text or "").lower()
    return (
        (code or "").strip().lower() == "rate_limit"
        or status_from_text(words) == 429
        or any(marker in words for marker in _RATE_LIMIT_MARKERS)
    )


def backoff_delay(
    retry_index: int, *, rand: random.Random | None = None, rate_limited: bool = False
) -> float:
    delays = RATE_LIMIT_BACKOFF if rate_limited else TRANSIENT_BACKOFF
    base = delays[min(retry_index, len(delays) - 1)]
    jitter = (rand or random).uniform(0.0, 0.25 * base)
    return round(base + jitter, 3)


def plan_recovery(
    kind: str,
    budget: RecoveryBudget,
    *,
    visible_output: bool,
    side_effects: bool,
    resumable: bool,
    rate_limited: bool = False,
    asked: float = 0.0,
    goes_on: bool = False,
) -> RecoveryPlan | None:
    """Decide whether one failed attempt is retried inside the same turn.

    ``resumable`` means the failed work lives in a durable Host task whose
    resume continues from saved progress (no write is repeated, earlier output
    stays in its own run). Anything else is only retried when the learner has
    seen nothing yet and no tool/card side effect happened, so a retry can
    neither duplicate visible text nor repeat an action.

    ``asked`` is the wait in seconds that the provider itself named. To ask
    sooner only earns the next refusal.

    ``goes_on`` means the attempt did not fail: its last message only reached
    the longest length of the model, and the Host writes the rest.
    """
    if goes_on:
        more = resumable and budget.continuations < MAX_CONTINUATIONS
        return RecoveryPlan(delay=0.0, reason="continue") if more else None
    if budget.attempts - budget.continuations >= MAX_ATTEMPTS:
        return None
    if kind in (CANCELLED, AUTH, QUOTA):
        return None
    if not resumable and (visible_output or side_effects):
        return None
    if kind == TRANSIENT and budget.transient_retries < MAX_TRANSIENT_RETRIES:
        delay = backoff_delay(budget.transient_retries, rate_limited=rate_limited)
        return RecoveryPlan(delay=max(delay, asked), reason="transient")
    if kind == REJECTED and budget.repair_retries < MAX_REPAIR_RETRIES:
        return RecoveryPlan(delay=0.3, repair=True, reason="rejected")
    if kind == OTHER and resumable and budget.other_retries < 1:
        return RecoveryPlan(delay=backoff_delay(0), reason="resume")
    return None


#: The longest wait that a provider may ask for before the learner is told.
MAX_RETRY_AFTER_SECONDS = 60.0


def asked_wait(exc: BaseException | None, text: str = "") -> float:
    """Seconds that a provider asks to wait, in a header or in its words; 0 when it names none."""
    from deeptutor.services.llm.error_mapping import retry_after_seconds

    named = next(
        (value for item in exception_chain(exc) if (value := retry_after_seconds(item)) is not None),
        None,
    )
    return (named if named is not None else stated_wait((text or failure_text(exc)).lower())) or 0.0


async def wait_to_repeat_call(exc: Exception, budget: RecoveryBudget) -> bool:
    """Wait after a failed model call that showed nothing; say if it may be repeated.

    For work of many model calls, such as a report or a quiz. Starting the whole
    turn again for one refused call costs all the calls before it. A failure that
    outlasts the waits carries ``retries_spent``, so that nobody waits again.
    """
    from deeptutor.services.llm.patience import say_wait

    kind = classify_failure(exc)
    if kind != TRANSIENT:
        return False
    asked = asked_wait(exc)
    limited = is_rate_limited(text=failure_text(exc)) or status_code_of(exc) == 429
    plan = plan_recovery(
        kind,
        budget,
        visible_output=False,
        side_effects=False,
        resumable=False,
        rate_limited=limited,
        asked=asked,
    )
    if plan is None or asked > MAX_RETRY_AFTER_SECONDS:
        exc.retries_spent = True  # type: ignore[attr-defined]
        return False
    consume(budget, plan)
    await say_wait(plan.delay, limited=limited)
    await asyncio.sleep(plan.delay)
    return True


def retry_deadline_seconds() -> float:
    try:
        value = float(os.environ.get(RETRY_DEADLINE_ENV, "") or DEFAULT_RETRY_DEADLINE_SECONDS)
    except (TypeError, ValueError):
        return DEFAULT_RETRY_DEADLINE_SECONDS
    return value if value > 0 else DEFAULT_RETRY_DEADLINE_SECONDS


def consume(budget: RecoveryBudget, plan: RecoveryPlan) -> None:
    budget.attempts += 1
    if plan.reason == "transient":
        budget.transient_retries += 1
    elif plan.reason == "rejected":
        budget.repair_retries += 1
    elif plan.reason == "continue":
        budget.continuations += 1
    else:
        budget.other_retries += 1


# ---------------------------------------------------------------------------
# Learner-facing text
# ---------------------------------------------------------------------------

_MESSAGES: dict[str, dict[str, str]] = {
    "transient": {
        "en": "The connection to the model was briefly interrupted. Your question is saved; press Retry to continue.",
        "zh": "与模型的连接暂时中断了。你的问题已经保存，点「重试」即可继续。",
        "ja": "モデルとの接続が一時的に途切れました。質問は保存されています。「再試行」を押すと続けられます。",
    },
    "partial": {
        "en": "The answer stopped partway. What was written so far is kept; press Retry to finish it.",
        "zh": "回答在中途停下了，已经写出的内容都保留着。点「重试」可以把它完成。",
        "ja": "回答が途中で止まりました。ここまでの内容は残っています。「再試行」を押すと続きを作成します。",
    },
    "rejected": {
        "en": "This reply could not be completed this time. Your question is saved; press Retry to try again.",
        "zh": "这次回答没能完成。你的问题已经保存，点「重试」再试一次。",
        "ja": "今回は回答を完成できませんでした。質問は保存されています。「再試行」でもう一度お試しください。",
    },
    "auth": {
        "en": "The model account or API key was not accepted. Reconnect the account or check the key in model settings, then press Retry; your question is saved.",
        "zh": "模型账号或 API 密钥没有通过验证。请在模型设置中重新连接账号或检查密钥，然后点「重试」；你的问题已经保存。",
        "ja": "モデルのアカウントまたは API キーが認証されませんでした。モデル設定でアカウントを再接続するかキーを確認してから「再試行」を押してください。質問は保存されています。",
    },
    "quota": {
        "en": "The model account has run out of balance or reached its usage limit. Your question is saved; top up with the provider or wait for the limit to reset, then press Retry.",
        "zh": "这个模型账号的余额用完了，或者到了用量上限。你的问题已经保存，到服务商的网站充值或等额度恢复后，点「重试」继续。",
        "ja": "モデルのアカウントの残高がなくなったか、利用上限に達しました。質問は保存されています。提供元のサイトで残高を補充するか、上限が戻ってから「再試行」を押してください。",
    },
    "image_unsupported": {
        "en": "The current model cannot read images. Choose a model that supports images, or send the question without the image.",
        "zh": "当前模型无法读取图片。请换一个支持图片的模型，或者去掉图片后再发送问题。",
        "ja": "現在のモデルは画像を読み取れません。画像に対応したモデルを選ぶか、画像を外して質問を送ってください。",
    },
    "shutdown": {
        "en": "The app restarted while answering. Your question is saved; press Retry to continue.",
        "zh": "回答过程中应用重新启动了。你的问题已经保存，点「重试」即可继续。",
        "ja": "回答中にアプリが再起動しました。質問は保存されています。「再試行」を押すと続けられます。",
    },
}

# ---------------------------------------------------------------------------
# Named causes
# ---------------------------------------------------------------------------
#
# A few failures are not provider failures and need their own guidance rather
# than "press Retry". Clients read ``metadata.cause_code`` with exactly these
# values; ``retryable`` is set explicitly for each one.

SOURCE_CHANGED = "execution_source_context_changed"
MASTERY_BINDING_CHANGED = "mastery_binding_changed"
FINISH_REJECTED = "capability_finish_rejected"
SURFACE_TOOL_UNAVAILABLE = "surface_tool_unavailable"
HARNESS_UNAVAILABLE = "harness_unavailable"
INPUT_REQUIRED = "input_required"
CONTENT_TOO_LONG = "content_too_long"
WINDOW_TOO_SMALL = "model_window_too_small"
MODEL_NOT_FOUND = "model_not_found"
MODEL_ADDRESS_WRONG = "model_address_wrong"
ACCESS_BLOCKED = "model_access_blocked"
MODEL_REQUIRED = "model_selection_required"
CERTIFICATE_REFUSED = "model_tls_failed"
SPENDING_LIMIT = "spending_limit_reached"
MODEL_DECLINED = "model_declined"
MODEL_UNREACHABLE = "model_unreachable"
#: The provider limits the questions, and names a wait that is longer than a turn waits.
MODEL_LIMITED = "model_limited_for_minutes"
DISK_FULL = "disk_full"
MODEL_REPEATS = "model_repeats_itself"
OUTPUT_LIMIT = "model_output_limit"
EMPTY_ANSWER = "empty_response"
TOOLS_UNSUPPORTED = "model_tools_unsupported"
IMAGE_UNSUPPORTED_CODE = "image_input_unsupported"

CAUSE_RETRYABLE: dict[str, bool] = {
    # The material changed under the request: retrying the same request
    # repeats the conflict. The learner reopens the source and sends again.
    SOURCE_CHANGED: False,
    # The next send loads the conversation's new topic.
    MASTERY_BINDING_CHANGED: True,
    FINISH_REJECTED: True,
    SURFACE_TOOL_UNAVAILABLE: True,
    HARNESS_UNAVAILABLE: True,
    # Resending an empty request cannot succeed; the learner types something.
    INPUT_REQUIRED: False,
    # The Host already shortened the conversation; the message itself is too long.
    CONTENT_TOO_LONG: False,
    # The learner gives the model on this computer a larger window, then retries.
    WINDOW_TOO_SMALL: True,
    # The learner corrects the model settings, then retries the same question.
    MODEL_NOT_FOUND: True,
    MODEL_ADDRESS_WRONG: True,
    # The learner changes the way through the network, or the service, then retries.
    ACCESS_BLOCKED: True,
    # The learner chooses a model, then sends the same message.
    MODEL_REQUIRED: True,
    # The learner corrects the clock or the proxy, or raises the limit, then retries.
    CERTIFICATE_REFUSED: True,
    SPENDING_LIMIT: True,
    # The learner waits, or chooses another model.
    MODEL_LIMITED: True,
    # The learner chooses another model, then retries; the same model declines again.
    MODEL_DECLINED: True,
    # The learner starts the proxy or finds a network, then retries.
    MODEL_UNREACHABLE: True,
    # The learner makes room, then sends the question again.
    DISK_FULL: True,
    # The learner words the question differently, or chooses another model.
    MODEL_REPEATS: True,
    # The learner says "continue", or asks about a smaller part.
    OUTPUT_LIMIT: True,
    EMPTY_ANSWER: True,
    # The learner picks a model that calls tools, or reads images, then retries
    # the same question. No client retries it by itself.
    TOOLS_UNSUPPORTED: True,
    IMAGE_UNSUPPORTED_CODE: True,
}
CAUSE_CODES = frozenset(CAUSE_RETRYABLE)

_CAUSE_ALIASES: dict[str, str] = {
    SOURCE_CHANGED: SOURCE_CHANGED,
    "source_context_changed": SOURCE_CHANGED,
    "readingrevisionconflict": SOURCE_CHANGED,
    MASTERY_BINDING_CHANGED: MASTERY_BINDING_CHANGED,
    FINISH_REJECTED: FINISH_REJECTED,
    SURFACE_TOOL_UNAVAILABLE: SURFACE_TOOL_UNAVAILABLE,
    "surface_tool_failed": SURFACE_TOOL_UNAVAILABLE,
    "surface_context_expired": SURFACE_TOOL_UNAVAILABLE,
    HARNESS_UNAVAILABLE: HARNESS_UNAVAILABLE,
    "host_unavailable": HARNESS_UNAVAILABLE,
    "execution_connection_interrupted": HARNESS_UNAVAILABLE,
    "execution_task_stalled": HARNESS_UNAVAILABLE,
    "harness_input_required": INPUT_REQUIRED,
    INPUT_REQUIRED: INPUT_REQUIRED,
    CONTENT_TOO_LONG: CONTENT_TOO_LONG,
    "context_window_exceeded": CONTENT_TOO_LONG,
    "model_context_exceeded": CONTENT_TOO_LONG,
    WINDOW_TOO_SMALL: WINDOW_TOO_SMALL,
    MODEL_NOT_FOUND: MODEL_NOT_FOUND,
    MODEL_ADDRESS_WRONG: MODEL_ADDRESS_WRONG,
    ACCESS_BLOCKED: ACCESS_BLOCKED,
    MODEL_LIMITED: MODEL_LIMITED,
    MODEL_REQUIRED: MODEL_REQUIRED,
    # The chosen model disappeared, or cannot run a turn, after it was admitted.
    "model_selection_unavailable": MODEL_REQUIRED,
    "model_not_allowed": MODEL_REQUIRED,
    TOOLS_UNSUPPORTED: TOOLS_UNSUPPORTED,
    IMAGE_UNSUPPORTED_CODE: IMAGE_UNSUPPORTED_CODE,
    "model_vision_unsupported": IMAGE_UNSUPPORTED_CODE,
    CERTIFICATE_REFUSED: CERTIFICATE_REFUSED,
    SPENDING_LIMIT: SPENDING_LIMIT,
    MODEL_DECLINED: MODEL_DECLINED,
    MODEL_UNREACHABLE: MODEL_UNREACHABLE,
    DISK_FULL: DISK_FULL,
    "enospc": DISK_FULL,
    MODEL_REPEATS: MODEL_REPEATS,
    OUTPUT_LIMIT: OUTPUT_LIMIT,
    EMPTY_ANSWER: EMPTY_ANSWER,
}
#: Codes whose cause may still be retried inside the turn (a Host that is
#: briefly restarting). Every other named cause ends the attempt at once:
#: repeating it would hit the same conflict or repeat a long stalled task.
_IN_TURN_RETRY_CODES = frozenset(
    {"host_unavailable", "execution_connection_interrupted", HARNESS_UNAVAILABLE}
)
_CAUSE_TOKEN = re.compile(r"[a-z][a-z0-9_]{5,}")

_CAUSE_MESSAGES: dict[str, dict[str, str]] = {
    SOURCE_CHANGED: {
        "en": "The video or document changed while this was being answered. Reopen it and send your question again; your conversation and notes are kept.",
        "zh": "回答期间视频或资料有了更新。请重新打开它，再发送一次问题；聊天和笔记都还在。",
        "ja": "回答中に動画や資料が更新されました。開き直してから、もう一度質問を送ってください。会話とメモは残っています。",
    },
    MASTERY_BINDING_CHANGED: {
        "en": "This conversation moved to a different learning goal. Send your message again to continue with it.",
        "zh": "这个对话已经切换到了新的学习目标。再发送一次消息，就会按新目标继续。",
        "ja": "この会話は別の学習目標に切り替わりました。もう一度メッセージを送ると、新しい目標で続けます。",
    },
    FINISH_REJECTED: {
        "en": "This step could not be finished this time. Your question is saved; press Retry to try again.",
        "zh": "这一步这次没能完成。你的问题已经保存，点「重试」再试一次。",
        "ja": "今回はこのステップを完了できませんでした。質問は保存されています。「再試行」でもう一度お試しください。",
    },
    SURFACE_TOOL_UNAVAILABLE: {
        "en": "A learning tool was not available just now. Your question is saved; press Retry to continue.",
        "zh": "刚才有一个学习工具暂时不可用。你的问题已经保存，点「重试」即可继续。",
        "ja": "学習ツールが一時的に使えませんでした。質問は保存されています。「再試行」を押すと続けられます。",
    },
    HARNESS_UNAVAILABLE: {
        "en": "The tutor's task service is not responding right now. Your question is saved; press Retry in a moment.",
        "zh": "辅导任务服务暂时没有响应。你的问题已经保存，稍后点「重试」即可。",
        "ja": "学習タスクのサービスが今応答していません。質問は保存されています。少し待ってから「再試行」を押してください。",
    },
    INPUT_REQUIRED: {
        "en": "Type a question or attach a readable file, then send it.",
        "zh": "请输入问题或附上一个可以读取的文件，然后再发送。",
        "ja": "質問を入力するか、読み取れるファイルを添付してから送信してください。",
    },
    CONTENT_TOO_LONG: {
        "en": "This is more text than the current model can read at once. Send it in smaller parts, attach it as a file, or choose a model with a larger context; your question and conversation are kept.",
        "zh": "这次的内容超过了当前模型一次能读的长度。请分成几段发送、作为文件附上，或者换一个上下文更长的模型；你的问题和聊天记录都还在。",
        "ja": "現在のモデルが一度に読める長さを超えています。分けて送るか、ファイルとして添付するか、より長い文脈に対応したモデルを選んでください。質問と会話は残っています。",
    },
    WINDOW_TOO_SMALL: {
        "en": "The context length of the current model is too small for DeepSteam. If the model runs on this computer (Ollama, LM Studio), raise its context length to 32K or more in the settings of that program, then send again; otherwise choose a model with a larger context. Your question and conversation are kept.",
        "zh": "当前模型的上下文长度太小，DeepSteam 用不了。如果模型在这台电脑上运行（Ollama、LM Studio），请在那个程序的设置里把上下文长度（Context length）调到 32K 或更大，然后重新发送；否则请换一个上下文更长的模型。你的问题和聊天记录都还在。",
        "ja": "現在のモデルのコンテキスト長が小さすぎて、DeepSteam では使えません。このコンピューターで動くモデル（Ollama、LM Studio）なら、そのプログラムの設定でコンテキスト長（Context length）を 32K 以上にしてから、もう一度送ってください。それ以外の場合は、より長い文脈に対応したモデルを選んでください。質問と会話は残っています。",
    },
    MODEL_LIMITED: {
        "en": "The model service limits the number of questions, and this account has to wait for several minutes. Press Retry after a while, or choose another model; your question is saved.",
        "zh": "模型服务限制了提问的次数，这个账号要再等好几分钟才能继续用。过一会儿点「重试」，或者换一个模型；你的问题已经保存。",
        "ja": "モデルのサービスが質問の回数を制限していて、このアカウントは数分以上待つ必要があります。しばらくしてから「再試行」を押すか、別のモデルを選んでください。質問は保存されています。",
    },
    MODEL_NOT_FOUND: {
        "en": "The provider does not offer the selected model. Check the model name and address in model settings, or choose another model, then press Retry; your question is saved.",
        "zh": "服务商那边找不到所选的模型。请在模型设置中检查模型名称和接口地址，或换一个模型，然后点「重试」；你的问题已经保存。",
        "ja": "選択したモデルが提供元に見つかりません。モデル設定でモデル名と接続先を確認するか、別のモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    MODEL_ADDRESS_WRONG: {
        "en": "There is no model service at the address of this connection; it may lead to the website of the provider. Enter the base URL from the provider's documentation in model settings, which usually ends in /v1, then press Retry; your question is saved.",
        "zh": "这个连接的接口地址上没有模型服务，它打开的可能是服务商的网页。请在模型设置中填服务商文档写的 base URL（通常以 /v1 结尾），然后点「重试」；你的问题已经保存。",
        "ja": "この接続の接続先にモデルのサービスがありません。提供元のウェブページのアドレスかもしれません。提供元の説明書にある base URL（ふつう /v1 で終わります）をモデル設定に入れてから「再試行」を押してください。質問は保存されています。",
    },
    ACCESS_BLOCKED: {
        "en": "The model service takes no requests from this network location, or the protection of its website stopped this one; the API key is not the reason. Check whether your proxy or VPN leads to a place that the service does not serve, or choose a model of another provider, then press Retry; your question is saved.",
        "zh": "模型服务不接受从当前网络位置发来的请求，或者它的网站防护拦下了这一次，和 API 密钥无关。请看看代理或 VPN 是不是连到了服务商不提供服务的地区，或者换一个服务商的模型，然后点「重试」；你的问题已经保存。",
        "ja": "モデルのサービスが、今のネットワークの場所からの要求を受け付けていないか、サイトの防護機能がこの要求を止めました。API キーが原因ではありません。プロキシや VPN が、サービスの対象外の地域につながっていないか確認するか、別の提供元のモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    MODEL_REQUIRED: {
        "en": "No model is ready for this conversation. Choose a model, or connect one in Settings, then send your message again; its text is kept.",
        "zh": "这个对话还没有可用的模型。请先选择一个模型，或到「设置」里连接一个，然后重新发送；消息内容已经保留。",
        "ja": "この会話で使えるモデルがありません。モデルを選ぶか、「設定」で接続してから、もう一度送信してください。メッセージの内容は残っています。",
    },
    CERTIFICATE_REFUSED: {
        "en": "The secure connection to the model could not be verified. Check this computer's date and time and its proxy or security software, then press Retry; your question is saved.",
        "zh": "和模型服务的安全连接没有通过验证。请检查电脑的日期和时间，以及代理或安全软件，然后点「重试」；你的问题已经保存。",
        "ja": "モデルとの安全な接続を確認できませんでした。パソコンの日付と時刻、プロキシやセキュリティソフトを確認してから「再試行」を押してください。質問は保存されています。",
    },
    SPENDING_LIMIT: {
        "en": "This month's model cost has reached the limit you set. Raise the limit under Usage statistics in Settings, or choose a model without a list price, then press Retry; your question is saved.",
        "zh": "这个月的模型花费已经到了你设定的上限。请在「设置」的用量统计里调高上限，或者换一个没有标价的模型，然后点「重试」；你的问题已经保存。",
        "ja": "今月のモデル利用額が、設定した上限に達しました。「設定」の使用量統計で上限を上げるか、価格表にないモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    MODEL_DECLINED: {
        "en": "The model's safety check stopped this answer, and the same words will probably be stopped again. Word the question differently, or choose another model and press Retry; your question is saved.",
        "zh": "模型的安全检查拦下了这次回答，用同样的说法再问，多半还会被拦下。换个说法再问，或者换一个模型后点「重试」；你的问题已经保存。",
        "ja": "モデルの安全確認が、この回答を止めました。同じ言い方では、また止められる可能性が高いです。言い方を変えて質問するか、別のモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    DISK_FULL: {
        "en": "The disk of this computer is full, so nothing new can be saved. Your earlier chats are safe. Make some room on it, then send the question again.",
        "zh": "这台电脑的硬盘满了，新的内容存不下来；以前的对话都还在。请先腾出一些空间，再重新提问。",
        "ja": "このパソコンのディスクがいっぱいで、新しい内容を保存できません。これまでの会話は残っています。空きを作ってから、もう一度質問してください。",
    },
    MODEL_REPEATS: {
        "en": "The model kept repeating the same step without getting further, so this answer was stopped. Word the question differently, or choose another model and press Retry; your question is saved.",
        "zh": "模型一直在重复同一个步骤，没有进展，所以停下了这次回答。换个说法再问，或者换一个模型后点「重试」；你的问题已经保存。",
        "ja": "モデルが同じ手順を繰り返すだけで進まなかったため、この回答を止めました。言い方を変えて質問するか、別のモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    OUTPUT_LIMIT: {
        "en": "This answer is longer than the model can write, and its thinking counts too. If part of it is there already, send “continue” to get the rest. Or ask about a smaller part, or lower the thinking strength.",
        "zh": "这次回答超出了模型能写的长度，思考的内容也算在里面。如果已经写出一部分，发送「继续」就能接着写；也可以把问题拆小一点，或者调低思考强度再试。",
        "ja": "この回答はモデルが書ける長さを超えました。思考の内容も長さに含まれます。途中まで書かれている場合は「続けて」と送ると続きを書きます。質問を小さく分けるか、思考の強さを下げてもかまいません。",
    },
    EMPTY_ANSWER: {
        "en": "The model sent back an empty answer several times. Try again a little later, or choose another model; your question is saved.",
        "zh": "模型连续几次都只返回了空白内容。稍后再试，或者换一个模型；你的问题已经保存。",
        "ja": "モデルから何度も空の回答が返されました。少し待ってからやり直すか、別のモデルを選んでください。質問は保存されています。",
    },
    IMAGE_UNSUPPORTED_CODE: _MESSAGES["image_unsupported"],
    TOOLS_UNSUPPORTED: {
        "en": "This model cannot call tools, and a conversation needs them to open materials and keep your learning records. Choose a model that supports tool calling, then press Retry; your question is saved.",
        "zh": "这个模型不能调用工具，而对话要靠工具来打开资料、记录学习。请换一个支持工具调用的模型，然后点「重试」；你的问题已经保存。",
        "ja": "このモデルはツールを呼び出せません。会話では、資料を開いたり学習を記録したりするためにツールを使います。ツールの呼び出しに対応したモデルを選んでから「再試行」を押してください。質問は保存されています。",
    },
    MODEL_UNREACHABLE: {
        "en": "The model service could not be reached, also after several attempts. Check the network, and that your proxy or VPN, or a model on your own computer, is running. If you no longer use a proxy, switch it off in the system settings. Then press Retry; your question is saved.",
        "zh": "试了几次都连不上模型服务。请检查网络，再看看代理、VPN 或本机的模型程序有没有在运行；已经不用代理的话，在系统设置里关掉它。然后点「重试」；你的问题已经保存。",
        "ja": "何度か試しましたが、モデルのサービスに接続できませんでした。ネットワークと、プロキシ、VPN、またはこのパソコンで動かすモデルが起動しているかを確認してください。プロキシをもう使っていない場合は、システム設定で切ってください。その後「再試行」を押してください。質問は保存されています。",
    },
}
_CAUSE_SAFE = frozenset(text for group in _CAUSE_MESSAGES.values() for text in group.values())
_LEARNER_SAFE = frozenset(
    text for group in _MESSAGES.values() for text in group.values()
) | _CAUSE_SAFE

_FAILURE_CODES = {
    TRANSIENT: "provider_unavailable",
    REJECTED: "provider_rejected",
    AUTH: "account_sign_in_required",
    QUOTA: "model_rate_or_quota_limit",
    OTHER: "internal_error",
}


def normalize_language(language: Any) -> str:
    value = str(language or "").strip().lower().replace("_", "-")
    if value.startswith("zh") or value in {"cn", "chinese"}:
        return "zh"
    if value.startswith("ja") or value == "jp":
        return "ja"
    return "en"


def script_language(text: Any) -> str:
    """``zh`` or ``ja`` for text in that script, else an empty string."""
    text = str(text or "")
    if any("\u3040" <= ch <= "\u30ff" for ch in text):
        return "ja"
    return "zh" if any("\u4e00" <= ch <= "\u9fff" for ch in text) else ""


def learner_message(kind: str, language: Any = "en", *, partial: bool = False) -> str:
    lang = normalize_language(language)
    if kind in ("shutdown", "image_unsupported"):
        key = kind
    elif kind in (AUTH, QUOTA):
        key = kind
    elif partial:
        key = "partial"
    elif kind == TRANSIENT:
        key = "transient"
    else:
        key = "rejected"
    return _MESSAGES[key][lang]


def is_learner_safe(text: Any) -> bool:
    return isinstance(text, str) and text in _LEARNER_SAFE


def failure_code_for(kind: str, code: str = "") -> str:
    """The code a client gets: ``code`` as reported, else the one of ``kind``.

    Every layer names a refused key or an empty account in its own way. The
    learner has to act on these two, so clients always get the same code.
    """
    if code and kind not in (AUTH, QUOTA):
        return code
    return _FAILURE_CODES.get(kind, "internal_error")


def normalize_cause(value: Any) -> str:
    """Return a known cause code for ``value`` (a code or alias), else ``""``."""
    text = str(value or "").strip().lower()
    return _CAUSE_ALIASES.get(text, "")


def _codes_of(exc: BaseException | None) -> list[str]:
    codes: list[str] = []
    for item in exception_chain(exc):
        codes.append(type(item).__name__)
        for attr in ("error_code", "code", "cause_code"):
            value = getattr(item, attr, None)
            if isinstance(value, str) and value:
                codes.append(value)
        detail = getattr(item, "detail", None)
        if isinstance(detail, dict):
            for key in ("code", "error_code", "cause_code"):
                value = detail.get(key)
                if isinstance(value, str) and value:
                    codes.append(value)
    return codes


def is_disk_full(exc: BaseException | None) -> bool:
    """Whether a file or a database could not grow. Windows has two numbers for it, and SQLite
    calls it an I/O error when already its shared memory finds no room."""
    return any(
        getattr(item, "errno", None) == errno.ENOSPC
        or getattr(item, "winerror", None) in (39, 112)
        or getattr(item, "sqlite_errorname", None) in ("SQLITE_FULL", "SQLITE_IOERR_SHMSIZE")
        for item in exception_chain(exc)
    )


def cause_of(exc: BaseException | None = None, *, code: Any = "", text: Any = "") -> str:
    """Name the cause of a failure when it is one of :data:`CAUSE_CODES`.

    Looks at explicit codes first (``error_code`` / ``code`` / an HTTP
    ``detail`` code), then at ``UPPER_SNAKE:`` prefixes and code tokens in the
    diagnostic text. Returns ``""`` for ordinary provider failures.
    """
    candidates = [str(code or ""), *_codes_of(exc)]
    for candidate in candidates:
        cause = normalize_cause(candidate)
        if cause == CONTENT_TOO_LONG and WINDOW_TOO_SMALL in f"{text or ''} {failure_text(exc)}".lower():
            return WINDOW_TOO_SMALL  # The library of the Host has one code for both.
        if cause:
            return cause
    if is_disk_full(exc):
        return DISK_FULL
    words = " ".join(part for part in (str(text or ""), failure_text(exc)) if part).lower()
    for token in _CAUSE_TOKEN.findall(words):
        cause = normalize_cause(token)
        if cause:
            return cause
    return ""


def cause_message(cause: str, language: Any = "en") -> str:
    return _CAUSE_MESSAGES[cause][normalize_language(language)]


def cause_blocks_retry(cause: str, code: Any = "") -> bool:
    """Whether a named cause ends the attempt without an in-turn retry."""
    if not cause:
        return False
    if cause in (MODEL_UNREACHABLE, OUTPUT_LIMIT, EMPTY_ANSWER):
        # A network comes back by itself after sleep, the Host goes on with a
        # message that got too long, and an empty answer is often the only one.
        return False
    if cause == HARNESS_UNAVAILABLE:
        return str(code or "").strip().lower() not in _IN_TURN_RETRY_CODES
    return True


def terminal_retryable(code: Any = "", cause: Any = "") -> bool:
    """The ``retryable`` flag a failed turn carries (calm retry by default)."""
    named = normalize_cause(cause) or normalize_cause(code)
    return CAUSE_RETRYABLE[named] if named else True


def public_failure(
    kind: str,
    language: Any = "en",
    *,
    partial: bool = False,
    code: str = "",
    cause: str = "",
) -> dict[str, Any]:
    """Terminal metadata a client may show. Never raw text.

    Provider failures are always retryable. A named cause carries its own
    guidance, its ``cause_code`` and an explicit ``retryable`` flag.
    """
    cause = normalize_cause(cause)
    if cause:
        return {
            "error_code": cause,
            "cause_code": cause,
            "retryable": CAUSE_RETRYABLE[cause],
            "message": cause_message(cause, language),
            **({"partial_response": True} if partial else {}),
        }
    return {
        "error_code": failure_code_for(kind, code),
        "retryable": True,
        "message": learner_message(kind, language, partial=partial),
        **({"partial_response": True} if partial else {}),
    }


# ---------------------------------------------------------------------------
# Automatic retry after a terminal failure
# ---------------------------------------------------------------------------
#
# ``retryable`` says whether the learner may press Retry. ``auto_retry`` says
# whether a client may regenerate the turn *by itself*. A regenerated turn
# runs from the start, so once a tool, command, card or graded answer has
# taken effect (or the learner already reads part of the answer) a silent
# regenerate would repeat it. Such a terminal carries ``auto_retry: False``
# and ``side_effects`` says whether an action already happened.

#: Failure codes that report an action whose outcome is unknown. Repeating
#: it, inside the turn or by a regenerate, may repeat a write.
NO_AUTO_RETRY_CODES = frozenset({"operation_outcome_uncertain"})
_SIDE_EFFECT_EVENT_TYPES = frozenset({"tool_call", "tool_result", "wait_for_input"})
TERMINAL_RETRY_KEYS = ("auto_retry", "side_effects")


def normalize_failure_code(code: Any) -> str:
    return str(code or "").strip().lower()


def code_blocks_auto_retry(code: Any) -> bool:
    return normalize_failure_code(code) in NO_AUTO_RETRY_CODES


def auto_retry_flags(
    *, side_effects: bool, visible_output: bool = False, code: Any = ""
) -> dict[str, Any]:
    """``{"auto_retry": False, "side_effects": ...}`` when a regenerate is unsafe, else ``{}``."""
    side_effects = bool(side_effects) or code_blocks_auto_retry(code)
    if side_effects or visible_output:
        return {"auto_retry": False, "side_effects": side_effects}
    return {}


def auto_retry_flags_from_events(events: Any, *, code: Any = "") -> dict[str, Any]:
    """Recover the flags of a failed turn from its persisted event journal.

    An explicit ``auto_retry`` on the last terminal error wins. Otherwise a
    tool call, tool result or posted question in the journal means an action
    already happened. A lost turn is marked before its closing events are
    written: until they are there, what it did after the last save is unknown.
    """
    side_effects = False
    closed = False
    explicit: dict[str, Any] = {}
    for event in events or ():
        if not isinstance(event, dict):
            continue
        kind = str(event.get("type") or "")
        metadata = event.get("metadata") if isinstance(event.get("metadata"), dict) else {}
        if kind in _SIDE_EFFECT_EVENT_TYPES:
            side_effects = True
        elif kind in ("error", "done"):
            closed = closed or kind == "done"
            if "auto_retry" in metadata:
                explicit = {key: metadata[key] for key in TERMINAL_RETRY_KEYS if key in metadata}
    if explicit.get("auto_retry") is False:
        explicit.setdefault("side_effects", side_effects)
        return explicit
    if normalize_failure_code(code) == "worker_lost" and not closed:
        return {"auto_retry": False, "side_effects": side_effects}
    return auto_retry_flags(side_effects=side_effects, code=code)


def worker_lost_failure(language: Any = "en") -> dict[str, Any]:
    """Terminal text and metadata for a turn whose worker disappeared."""
    return {
        "content": learner_message("shutdown", language),
        "metadata": {
            "turn_terminal": True,
            "status": "failed",
            "error_code": "worker_lost",
            "retryable": True,
        },
    }


def kind_of_terminal(code: Any, text: Any = "", status: Any = None) -> str:
    """Classify a persisted/emitted terminal error (no exception available)."""
    code_text = str(code or "")
    if code_text.strip().lower() == "server_shutdown":
        return "shutdown"
    return classify_failure(
        text=str(text or ""),
        code=code_text,
        status=status if isinstance(status, int) and not isinstance(status, bool) else None,
    )


def sanitize_terminal_error(
    content: Any,
    metadata: dict[str, Any] | None,
    language: Any = "en",
    *,
    partial: bool = False,
) -> tuple[str, dict[str, Any], bool]:
    """Make one terminal error event learner-safe.

    Returns ``(content, metadata, changed)``. A cancellation is left as it is
    (the client shows "Stopped"). Any other terminal error gets a calm,
    localized message, ``retryable=True`` and no raw provider text; the
    caller logs the original. Idempotent for text this module produced.
    """
    meta = dict(metadata or {})
    if meta.get("status") == "cancelled":
        return str(content or ""), meta, False
    text = str(content or "")
    partial = partial or bool(meta.get("partial_response"))
    changed = False
    execution_error = meta.get("execution_error")
    cause = normalize_cause(meta.get("cause_code")) or cause_of(
        code=meta.get("error_code"),
        text=" ".join(
            [
                text,
                str(execution_error.get("code") or "") if isinstance(execution_error, dict) else "",
            ]
        ),
    )
    if cause:
        if text not in _CAUSE_MESSAGES[cause].values():
            text = cause_message(cause, language)
            changed = True
        if meta.get("cause_code") != cause:
            meta["cause_code"] = cause
            changed = True
        if not normalize_cause(meta.get("error_code")):
            meta["error_code"] = cause
            changed = True
        retryable = CAUSE_RETRYABLE[cause]
    else:
        if not is_learner_safe(text):
            kind = kind_of_terminal(meta.get("error_code"), text)
            text = learner_message(kind, language, partial=partial)
            meta["error_code"] = failure_code_for(
                kind if kind != "shutdown" else OTHER, str(meta.get("error_code") or "")
            )
            changed = True
        retryable = terminal_retryable(meta.get("error_code"))
    if meta.get("retryable") is not retryable:
        meta["retryable"] = retryable
        changed = True
    if code_blocks_auto_retry(meta.get("error_code")) and (
        meta.get("auto_retry") is not False or meta.get("side_effects") is not True
    ):
        # The Host could not tell whether an action took effect.
        meta["auto_retry"] = False
        meta["side_effects"] = True
        changed = True
    execution_error = meta.get("execution_error")
    if isinstance(execution_error, dict) and "message" in execution_error:
        meta["execution_error"] = {
            key: execution_error[key] for key in ("code", "phase", "trace_id") if key in execution_error
        }
        changed = True
    for key in ("error", "detail", "traceback", "exception"):
        if key in meta:
            meta.pop(key)
            changed = True
    return text, meta, changed


# ---------------------------------------------------------------------------
# Request repair
# ---------------------------------------------------------------------------

_IMAGE_PART_TYPES = frozenset({"image_url", "input_image", "image"})
_TEXT_PART_TYPES = frozenset({"text", "input_text", "output_text"})
_OPTIONAL_PARAMS = (
    "parallel_tool_calls",
    "service_tier",
    "store",
    "metadata",
    "prediction",
    "logprobs",
    "top_logprobs",
    "seed",
    "user",
)
_REASONING_PARAMS = ("reasoning_effort", "reasoning", "thinking", "enable_thinking", "thinking_budget")
_MISSING_MODEL = re.compile(
    r"\bmodel\b[^\n]{0,160}?\b(?:not exist|not found|not available)\b|not found the model|\bunknown model\b|模型不存在",
    re.IGNORECASE,
)


#: A model that calls no tools: Ollama, OpenRouter, Groq, Gemma, SiliconFlow, and vLLM and llama.cpp where it is
#: switched off. These two are the same as in integration/harness/model_failures.mjs.
_NO_TOOLS = re.compile(
    r"model_tools_unsupported"
    r"|(?:does not|doesn't|do not) support (?:native )?(?:tools?\b(?! choice)|tool[ -]?(?:use|call)|function[ -]?call)"
    r"|(?<!parallel )\b(?:tools?|tool use|tool call(?:s|ing)?|function[ -]?call(?:s|ing)?)[`'\"]?(?: is| are)? not (?:supported|enabled)"
    r"|(?:unknown|unsupported|unrecognized) (?:request )?(?:parameter|argument|field)s?(?: supplied)?:? ?['\"`]?tools\b(?![.\[])"
    r"|endpoints found that support (?:tool use|the provided .?tool_choice)|tool choice requires|tools param requires"
    r"|不支持 ?(?:工具|函数调用|function|tools?\b)"
)
#: A model that reads no pictures: Ollama, DeepSeek, OpenRouter, vLLM, xAI, OpenAI, SiliconFlow, GLM.
_NO_PICTURES = re.compile(
    r"model_vision_unsupported|"
    r"(?:does not|doesn't) support (?:the )?(?:vision|images?\b(?! (?:larger|bigger|above|over|in|of|with))|image[ _-]?(?:input|content|url)|multi-?modal)"
    r"|image(?:_url|s| inputs?| content)?['\"`]? (?:is |are )?not (?:supported|enabled)"
    r"|no endpoints found that support image input|image_url is only supported by|unknown variant ['\"`]image_url"
    r"|missing data required for image input|at most 0 image|not a (?:multi-?modal|vision) model|not a vlm\b"
    r"|content(?:\[\d+\])?\.type[^\n]*取值范围\W*text\W*\]|不支持 ?(?:图片|图像|视觉|多模态)"
)


#: A relay answers the address of its website with the start page and the status 200, others with the 404 or 405 of
#: their web server.
_NO_SERVICE = re.compile(r"invalid url \(|404 page not found|404 not_found|cannot post /|<!doctype html|<html")


def no_service_there(status: int | None, text: str) -> bool:
    """Whether the address of a connection leads to something other than a model service."""
    text = (text or "").lower()
    return MODEL_ADDRESS_WRONG in text or status == 405 or status == 404 and bool(_NO_SERVICE.search(text))


#: Refusals because of the place that a request comes from, with a key that is in order: OpenAI, Claude, Gemini, Groq,
#: OpenRouter, Cloudflare, relays that tie a key to addresses; and the protection of a website, in the words of
#: Cloudflare, Alibaba Cloud and BaoTa. The same as in integration/harness/model_failures.mjs.
_ACCESS_BLOCKED = re.compile(
    r"model_access_blocked|unsupported_country|country, region, or territory not supported|user location is not supported|unsupported_location"
    r"|not (?:currently )?(?:available|supported) in your (?:country|region|location)|unavailable in this region"
    r"|check your network settings|denied by security policy|request not allowed(?! (?:for|by|with|in|on)\b)|不在令牌允许访问"
    r"|your request was blocked(?! (?:by|due|because|for)\b)|you have been blocked|just a moment\.\.\.|error code: 10(?:0[6-9]|1[0-2]|20)\b"
    r"|访问被阻断|网站管理员设置拦截"
)
#: Whoever checks a key answers in JSON. A web page comes from what stands before the service; the bare page of nginx
#: does not say what for.
_WEB_PAGE = re.compile(r"<!doctype html|<html")
_BARE_PAGE = re.compile(r"<center>(?:nginx|openresty)")


def is_access_blocked(status: int | None, text: str) -> bool:
    """Whether the way to the service was closed, not the account."""
    text = (text or "").lower()
    return (
        status == 451
        or bool(_ACCESS_BLOCKED.search(text))
        or status == 403 and bool(_WEB_PAGE.search(text)) and not _BARE_PAGE.search(text)
    )


def calls_no_tools(text: str) -> bool:
    return bool(_NO_TOOLS.search((text or "").lower()))


def reads_no_pictures(text: str) -> bool:
    return bool(_NO_PICTURES.search((text or "").lower()))


def is_missing_model(text: str) -> bool:
    """Whether a provider says that it does not know the model name."""
    return bool(_MISSING_MODEL.search(text or ""))


def is_oversized_request(text: str) -> bool:
    """Whether a rejection says that the text itself is too long for the model."""
    hints = request_hints(text)
    return "context" in hints and "image" not in hints


#: How providers say it without the usual words: GLM, SiliconFlow, Volcengine, Alibaba Cloud, Gemini, xAI,
#: Kimi, Claude, Groq, vLLM, llama.cpp. They speak of the text, so a picture beside it changes nothing.
#: The same as in integration/harness/model_failures.mjs.
_TOO_LONG = re.compile(
    r"prompt (?:exceeds max length|超长)|(?:prompt_|total_|input)token\w*\W.{0,60}max_(?:model_)?seq_len"
    r"|(?:prompt |input )token count.{0,40}exceeds|(?:model token|token length exceed model) limit"
    r"|maximum (?:prompt|model|allowed input) length|range of input length|max message tokens"
    r"|reduce the length of (?:the|your) (?:messages|prompt|input)|context (?:size|limit)|max input characters"
    r"|(?:输入|提示词|内容)(?:超长|过长)|上下文(?:长度|窗口)?.{0,6}(?:超|过长)|超[过出].{0,12}上下文",
    re.IGNORECASE,
)

# The wording differs per provider, and most messages also give the size of the
# request. The first pattern that matches decides, so the exact ones come first.
_CONTEXT_LIMITS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"maximum context length(?: of| is)?\s*\(?([\d,]+)",
        r"\bn_ctx\W{1,5}([\d,]+)",
        r"context length of only ([\d,]+)",
        r"(?:maximum (?:prompt|model|allowed input) length|maximum number of tokens allowed|configured limit"
        r"|context (?:length|window|size)|token limit|exceeds the limit)(?: of| is|:)?\s*\(?([\d,]+)",
        r"input length should be \[\d+,\s*([\d,]+)\]",
        r"([\d,]+)(?: tokens?)? maximum\b",
        r"_tokens\b.{0,60}max_seq_len\s*\(?([\d,]+)",
        r"max_model_seq_len\w*, [\d,]+ vs ([\d,]+)",
        r"context limit: [\d,]+ \+ [\d,]+ > ([\d,]+)",
    )
)


def stated_context_limit(text: str) -> int | None:
    """The window size that a provider names when it refuses an oversized request."""
    for pattern in _CONTEXT_LIMITS:
        found = pattern.search(text or "")
        digits = found.group(1).replace(",", "") if found else ""
        if digits:
            return int(digits)
    return None


def request_hints(text: str) -> set[str]:
    words = (text or "").lower()
    hints: set[str] = set()
    too_long = bool(_TOO_LONG.search(words))
    if not too_long and any(m in words for m in ("image", "vision", "multimodal", "multi-modal", "picture")):
        hints.add("image")
    # A bare 413 also stood in the numbers and times that a service gives its requests, and in ports.
    if too_long or re.search(r"\b413\b", words) or any(
        m in words
        for m in (
            "context length",
            "context_length",
            "context window",
            "maximum context",
            "too many tokens",
            "prompt is too long",
            "too large",
            "too long",
        )
    ):
        hints.add("context")
    if any(m in words for m in ("reasoning", "thinking", "effort")):
        hints.add("reasoning")
    if any(
        m in words
        for m in (
            "unrecognized request argument",
            "unknown parameter",
            "unsupported parameter",
            "extra inputs are not permitted",
            "extra_forbidden",
            "unexpected keyword",
        )
    ):
        hints.add("param")
    return hints


def _is_blank(content: Any) -> bool:
    if content is None:
        return True
    if isinstance(content, str):
        return not content.strip()
    if isinstance(content, list):
        return not content
    return False


def _strip_images(content: Any) -> tuple[Any, bool]:
    if not isinstance(content, list):
        return content, False
    kept = [
        part
        for part in content
        if not (isinstance(part, dict) and part.get("type") in _IMAGE_PART_TYPES)
    ]
    return kept, len(kept) != len(content)


def _clean_parts(content: Any) -> Any:
    if not isinstance(content, list):
        return content
    return [
        part
        for part in content
        if not (
            isinstance(part, dict)
            and part.get("type") in _TEXT_PART_TYPES
            and not str(part.get("text") or "").strip()
        )
    ]


def _valid_tool_call(call: Any) -> bool:
    if not isinstance(call, dict) or not call.get("id"):
        return False
    function = call.get("function")
    return isinstance(function, dict) and bool(function.get("name"))


def _repair_arguments(call: dict[str, Any]) -> bool:
    function = call.get("function") or {}
    arguments = function.get("arguments")
    if isinstance(arguments, dict):
        function["arguments"] = json.dumps(arguments, ensure_ascii=False)
        return True
    if arguments is None or (isinstance(arguments, str) and not arguments.strip()):
        function["arguments"] = "{}"
        return True
    if isinstance(arguments, str):
        try:
            json.loads(arguments)
        except ValueError:
            function["arguments"] = "{}"
            return True
    return False


def _merge_content(first: Any, second: Any) -> Any:
    if isinstance(first, str) and isinstance(second, str):
        return f"{first}\n\n{second}"
    as_parts = lambda value: (  # noqa: E731
        value if isinstance(value, list) else [{"type": "text", "text": str(value or "")}]
    )
    return as_parts(first) + as_parts(second)


def _message_chars(message: dict[str, Any]) -> int:
    return len(json.dumps(message, ensure_ascii=False, default=str))


def _trim_to_budget(
    messages: list[dict[str, Any]], max_chars: int
) -> tuple[list[dict[str, Any]], bool]:
    head = []
    index = 0
    while index < len(messages) and messages[index].get("role") in ("system", "developer"):
        head.append(messages[index])
        index += 1
    body = messages[index:]
    if not body:
        return messages, False
    budget = max(0, max_chars - sum(_message_chars(item) for item in head))
    kept: list[dict[str, Any]] = []
    used = 0
    for message in reversed(body):
        size = _message_chars(message)
        if kept and used + size > budget:
            break
        kept.append(message)
        used += size
    kept.reverse()
    # Never start the tail inside a tool exchange: advance to a user message.
    start = 0
    while start < len(kept) - 1 and kept[start].get("role") != "user":
        start += 1
    if kept and kept[start].get("role") != "user":
        start = 0
    kept = kept[start:]
    if len(kept) == len(body):
        return messages, False
    return head + kept, True


def repair_messages(
    messages: Any,
    *,
    drop_images: bool = False,
    max_chars: int | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return a provider-safe copy of ``messages`` and what was changed.

    Only structurally invalid content is removed: tool results that answer no
    preceding call, tool calls that never received a result, empty turns and
    successive same-role turns. Images and old history are dropped only when
    asked. The final user message is always kept.
    """
    if not isinstance(messages, list):
        return messages, []
    changes: list[str] = []
    work: list[dict[str, Any]] = []
    for item in messages:
        if not isinstance(item, dict) or not item.get("role"):
            changes.append("dropped_malformed_message")
            continue
        work.append(copy.deepcopy(item))

    if drop_images:
        stripped = False
        for message in work:
            content, removed = _strip_images(message.get("content"))
            if removed:
                message["content"] = content
                stripped = True
        if stripped:
            changes.append("dropped_images")

    # Pair every assistant tool call with the results that immediately follow it.
    paired: list[dict[str, Any]] = []
    index = 0
    while index < len(work):
        message = work[index]
        role = message.get("role")
        if role == "assistant" and message.get("tool_calls"):
            raw_calls = message.get("tool_calls")
            calls = [call for call in raw_calls if _valid_tool_call(call)] if isinstance(raw_calls, list) else []
            if len(calls) != (len(raw_calls) if isinstance(raw_calls, list) else 1):
                changes.append("dropped_malformed_tool_call")
            results: list[dict[str, Any]] = []
            cursor = index + 1
            while cursor < len(work) and work[cursor].get("role") == "tool":
                results.append(work[cursor])
                cursor += 1
            answered = {str(item.get("tool_call_id") or "") for item in results}
            kept_calls = [call for call in calls if str(call["id"]) in answered]
            if len(kept_calls) != len(calls):
                changes.append("dropped_unanswered_tool_call")
            for call in kept_calls:
                if _repair_arguments(call):
                    changes.append("repaired_tool_arguments")
            kept_ids = {str(call["id"]) for call in kept_calls}
            seen: set[str] = set()
            kept_results = []
            for result in results:
                call_id = str(result.get("tool_call_id") or "")
                if call_id in kept_ids and call_id not in seen:
                    seen.add(call_id)
                    if _is_blank(result.get("content")):
                        result["content"] = "(no output)"
                    kept_results.append(result)
                else:
                    changes.append("dropped_orphan_tool_result")
            if kept_calls:
                message["tool_calls"] = kept_calls
                paired.append(message)
                paired.extend(kept_results)
            else:
                message.pop("tool_calls", None)
                paired.append(message)
            index = cursor
            continue
        if role == "tool":
            changes.append("dropped_orphan_tool_result")
            index += 1
            continue
        paired.append(message)
        index += 1

    last_user = max(
        (position for position, item in enumerate(paired) if item.get("role") == "user"),
        default=-1,
    )
    cleaned: list[dict[str, Any]] = []
    for position, message in enumerate(paired):
        role = message.get("role")
        content = _clean_parts(message.get("content"))
        if content is not message.get("content"):
            message["content"] = content
        if role == "assistant" and message.get("tool_calls"):
            if _is_blank(message.get("content")):
                message["content"] = None
            cleaned.append(message)
            continue
        if _is_blank(message.get("content")) and position != last_user:
            changes.append("dropped_empty_message")
            continue
        previous = cleaned[-1] if cleaned else None
        if (
            previous is not None
            and role in ("user", "assistant")
            and previous.get("role") == role
            and not previous.get("tool_calls")
            and not message.get("tool_calls")
        ):
            previous["content"] = _merge_content(previous.get("content"), message.get("content"))
            changes.append("merged_successive_messages")
            continue
        cleaned.append(message)

    if max_chars is not None and max_chars > 0:
        trimmed, did_trim = _trim_to_budget(cleaned, max_chars)
        if did_trim:
            cleaned = trimmed
            changes.append("trimmed_history")

    # Report each kind once, in first-seen order.
    unique = list(dict.fromkeys(changes))
    if not any(item.get("role") == "user" for item in cleaned) and any(
        isinstance(item, dict) and item.get("role") == "user" for item in messages
    ):
        # Never make a request worse than the original.
        return list(messages), []
    return cleaned, unique


def total_chars(messages: Any) -> int:
    if not isinstance(messages, list):
        return 0
    return sum(_message_chars(item) for item in messages if isinstance(item, dict))


def repair_request(kwargs: dict[str, Any], error_text: str = "") -> tuple[dict[str, Any], list[str]]:
    """Repair an OpenAI-style request after a rejection. Returns (kwargs, changes)."""
    hints = request_hints(error_text)
    repaired = dict(kwargs)
    messages = kwargs.get("messages")
    max_chars = None
    if "context" in hints and isinstance(messages, list):
        max_chars = max(4000, total_chars(messages) // 2)
    new_messages, changes = repair_messages(
        messages,
        drop_images="image" in hints,
        max_chars=max_chars,
    )
    if changes:
        repaired["messages"] = new_messages
    if "reasoning" in hints:
        dropped = False
        for key in _REASONING_PARAMS:
            if repaired.get(key) is None:
                continue
            if key == "reasoning_effort":
                repaired[key] = None
            else:
                repaired.pop(key)
            dropped = True
        extra = repaired.get("extra_body")
        if isinstance(extra, dict):
            trimmed = {k: v for k, v in extra.items() if k not in _REASONING_PARAMS}
            if len(trimmed) != len(extra):
                repaired["extra_body"] = trimmed
                dropped = True
        if dropped:
            changes = [*changes, "dropped_reasoning_params"]
    if "param" in hints:
        removed = [key for key in _OPTIONAL_PARAMS if key in repaired]
        for key in removed:
            repaired.pop(key, None)
        if removed:
            changes = [*changes, "dropped_optional_params"]
    return repaired, changes


__all__ = [
    "AUTH",
    "CANCELLED",
    "MAX_ATTEMPTS",
    "wait_to_repeat_call",
    "OTHER",
    "QUOTA",
    "REJECTED",
    "TRANSIENT",
    "RecoveryBudget",
    "RecoveryPlan",
    "backoff_delay",
    "classify_failure",
    "consume",
    "exception_chain",
    "failure_code_for",
    "failure_text",
    "is_learner_safe",
    "is_rejected_request",
    "kind_of_terminal",
    "learner_message",
    "normalize_language",
    "plan_recovery",
    "public_failure",
    "repair_messages",
    "repair_request",
    "request_hints",
    "sanitize_terminal_error",
    "status_code_of",
    "total_chars",
]
