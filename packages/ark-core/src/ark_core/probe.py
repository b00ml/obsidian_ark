"""Model connectivity probe: one minimal live call, classified and redacted.

Shared by `POST /v1/models/check` and `ark doctor --probe` (spec §6「保存前连通性探针」).
The caller asks one model one tiny question through LiteLLM with a short timeout and
`max_tokens=1`, and gets back a structured verdict: did the endpoint answer, and if not,
in which of a handful of stable categories — each with a human hint that says what to fix.

Classification is deterministic and side-effect free: it reads the exception class name,
the HTTP status LiteLLM attached and the cause chain (a connection refusal surfaces as a
generic 500 whose cause names the real problem). Error text always passes through
`ark_core.security.redact`, so no response or log line can echo an API key.
"""

from dataclasses import asdict, dataclass
from time import perf_counter

DEFAULT_PROBE_TIMEOUT = 10.0

PROBE_CATEGORIES = ("ok", "auth", "not_found", "network", "rate_limit", "timeout", "upstream", "config")

#: One actionable sentence per category, in the language the CLI speaks. `ark doctor --probe`
#: prints these verbatim; the HTTP endpoint returns them as `hint`.
HINTS = {
    "ok": "连通正常,可以保存并使用该模型配置。",
    "auth": "认证失败:检查对应服务商的 API Key 是否已写入知识库的 .env(或对应环境变量),Key 是否正确且未被撤销。",
    "not_found": "服务商返回模型不存在:检查模型名拼写,以及该 Key 是否有权限访问此模型。",
    "network": "无法建立连接:检查 api_base 域名拼写、本机网络或代理设置,以及服务商是否可达。",
    "rate_limit": "触发限流:稍后重试,或检查该 Key 的配额与并发上限。",
    "timeout": "请求超时:服务端响应过慢或网络不稳。探针用的是短超时,稍后可重试。",
    "upstream": "服务商返回 5xx:上游暂时不可用,稍后重试;持续出现时查看服务商状态页。",
    "config": "请求被拒绝(配置类错误):检查 api_base 是否为 OpenAI 兼容端点(通常以 /v1 结尾),模型名与请求格式是否被该端点支持。",
}

#: Errors whose message names the real problem even though the class says something else.
_MISSING_CREDENTIALS = "missing credentials"
_MESSAGE_CAP = 300


@dataclass(frozen=True)
class ProbeResult:
    """What one probe learned. `message` is redacted; `hint` says what to do about it."""

    ok: bool
    model: str
    latency_ms: int
    category: str
    message: str
    hint: str

    def as_dict(self) -> dict:
        return asdict(self)


def _cause_names(exc: BaseException) -> set[str]:
    """The exception's own class name plus every cause's, uppermost first."""
    names = {type(exc).__name__}
    cause = exc.__cause__ or exc.__context__
    while cause is not None and len(names) < 8:
        names.add(type(cause).__name__)
        cause = cause.__cause__ or cause.__context__
    return names


def classify_exception(exc: BaseException) -> str:
    """The stable category for one failed model call.

    LiteLLM wraps provider errors one or two layers deep, and a connection refusal
    arrives as a generic 500 whose cause chain names the real failure — so both the
    attached status and the cause names are read before falling back to "upstream".
    """
    import litellm

    names = _cause_names(exc)
    status = getattr(exc, "status_code", None)
    message = str(exc)
    lowered = message.lower()

    if "ContextWindowExceededError" in names:
        return "config"
    if "RateLimitError" in names or status == 429:
        return "rate_limit"
    if "Timeout" in names or "APITimeoutError" in names:
        return "timeout"
    if _MISSING_CREDENTIALS in lowered:
        return "auth"
    if "AuthenticationError" in names or status in (401, 403):
        return "auth"
    if "NotFoundError" in names or status == 404:
        return "not_found"
    if isinstance(exc, litellm.exceptions.BadRequestError):
        return "config"
    if "APIConnectionError" in names or "ConnectError" in names or "MidStreamFallbackError" in names:
        return "network"
    if status is not None and 400 <= status < 500:
        return "config"
    return "upstream"


def _detail(exc: BaseException) -> str:
    """The redacted, capped one-line story of a failure."""
    from ark_core.security import redact

    text = redact(f"{type(exc).__name__}: {exc}")
    return text[:_MESSAGE_CAP]


async def probe_model(
    model: str,
    api_base: str | None = None,
    *,
    timeout: float = DEFAULT_PROBE_TIMEOUT,
    caller=None,
) -> ProbeResult:
    """Ask `model` one tiny question and classify the outcome.

    `caller` is the seam tests inject at: by default it is one non-streaming LiteLLM
    completion with `max_tokens=1`, no retries (the probe owns its single attempt) and the
    caller's short timeout. Any answer — even an empty one — proves the endpoint
    authenticated, found the model and served it, so it probes as `ok`.
    """
    if caller is None:
        import litellm

        async def caller(**kwargs):
            return await litellm.acompletion(**kwargs)

    started = perf_counter()
    try:
        await caller(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            api_base=api_base,
            api_key=None,
            stream=False,
            max_tokens=1,
            timeout=timeout,
            num_retries=0,
        )
    except Exception as e:  # noqa: BLE001 - every failure mode is a classified verdict, not a crash
        category = classify_exception(e)
        return ProbeResult(
            ok=False,
            model=model,
            latency_ms=int((perf_counter() - started) * 1000),
            category=category,
            message=_detail(e),
            hint=HINTS[category],
        )
    return ProbeResult(
        ok=True,
        model=model,
        latency_ms=int((perf_counter() - started) * 1000),
        category="ok",
        message="探活成功",
        hint=HINTS["ok"],
    )
