# Model backends besides Gemini.
#
# Three kinds, all reached through the same small client shape rp_core already uses
# (chats.create / models.list / models.generate_content):
#
#   DeepSeek     OpenAI-style chat completions at https://api.deepseek.com (API key required)
#   Local LLM    any OpenAI-style server, e.g. vLLM or llama.cpp at http://host:port/v1 (key optional)
#   Claude Code  the local `claude` CLI in print mode, using the account it is signed in to
#   OpenRouter   OpenAI-style chat completions at https://openrouter.ai/api/v1 (API key required)
#
# Model ids carry a prefix: 'deepseek:deepseek-flash', 'local:<model>', 'claude:sonnet', 'openrouter:<id>'. A bare id
# goes to Gemini, so the existing fallback chain keeps working unchanged.
#
# Thinking is off by default. DeepSeek's chat endpoint is thinking-ON by default, so "off" is sent
# explicitly as {"thinking": {"type": "disabled"}}.
import atexit
import datetime
import json
import os
import queue
import shutil
import socket
import subprocess
import tempfile
import threading
import re
import time
from types import SimpleNamespace
import urllib.error
import urllib.parse
import urllib.request

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODELS = ("deepseek-flash", "deepseek-v4-pro")
CLAUDE_MODELS = ("sonnet", "opus", "haiku")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_LIST_TTL = 900     # seconds a fetched free-model list is reused
OPENROUTER_LIST_TIMEOUT = 10  # the model list is fetched while a page loads, so it gets a short timeout
OPENROUTER_DOWN_RETRY = 60    # seconds before an unreachable or spent OpenRouter is checked again for the picker
TIMEOUT = 180
PREFIXES = {"deepseek:": "deepseek", "local:": "local", "claude:": "claude", "openrouter:": "openrouter",
            "opencode:": "opencode"}

_MODEL_VER_RE = re.compile(r"claude-(?:\w+-)?(\d+(?:\.\d+)?)")
_OPENROUTER_BLOCKED_EXACT = frozenset({
    "kt/midm-k-3.0-pro", "mancer/weaver", "meituan/longcat-2.0",
    "meta-llama/llama-3.1-70b-instruct", "meta-llama/llama-3.1-8b-instruct",
    "meta-llama/llama-3.2-1b-instruct", "meta-llama/llama-3.2-3b-instruct",
    "meta-llama/llama-3.3-70b-instruct", "meta-llama/llama-4-maverick",
    "meta-llama/llama-4-scout", "inference-net/schematron-v2-turbo",
    "inference-net/schematron-v2-small",
    "meta/muse-ember", "meta/muse-glimmer-30b", "meta/muse-spark-1.1",
    "meta/muse-spark-1.2", "meta/muse-spark-1.3", "meta/muse-spark-open",
    "meta/muse-wonder", "microsoft/phi-4", "minimax/minimax-m2.5",
    "minimax/minimax-m2.7", "minimax/minimax-m3", "minimax/minimax-m3.1-flash",
    "minimax/minimax-m3:batch", "mistralai/codestral-2508", "mistralai/devstral-2512",
    "moondream/moondream3-preview", "moondream/moondream3.1-9b-a2b",
    "morph/morph-v3-fast", "morph/morph-v3-large", "motif-technologies/motif-3",
    "mistralai/ministral-14b-2512", "mistralai/ministral-3b-2512", "mistralai/ministral-8b-2512",
    "mistralai/mistral-large", "mistralai/mistral-large-2407", "mistralai/mistral-large-2512",
    "mistralai/mistral-large-4-0", "mistralai/mistral-medium-3", "mistralai/mistral-medium-3-5",
    "mistralai/mistral-medium-3-5:batch", "mistralai/mistral-medium-3.1", "mistralai/mistral-nemo",
    "mistralai/mistral-saba", "mistralai/mistral-small-24b-instruct-2501",
    "mistralai/mistral-small-2603", "mistralai/mistral-small-3.1-24b-instruct",
    "mistralai/mistral-small-3.2-24b-instruct", "mistralai/mixtral-8x22b-instruct",
    "mistralai/voxtral-small-24b-2507",
    "nex-agi/nex-n2.5-mini", "nex-agi/nex-n2.5-pro", "nex-agi/nex-n2.6",
    "nvidia/nemotron-3-nano-30b-a3b", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "nvidia/nemotron-3.5-super-vl", "nvidia/switchyard",
    "openrouter/bodybuilder", "openrouter/free", "openrouter/fusion", "openrouter/pareto-code",
    "particle-ai/particle-1", "particle-ai/particle-1:free",
    "perceptron/perceptron-mk1", "perceptron/perceptron-mk1.5",
    "perplexity/sonar", "perplexity/sonar-deep-research", "perplexity/sonar-pro",
    "perplexity/sonar-pro-search", "perplexity/sonar-reasoning-pro",
    "prism-ml/ternary-bonsai-2-27b", "prism-ml/ternary-bonsai-2-9b",
    "qwen/qwen-2.5-coder-32b-instruct", "qwen/qwen3-coder", "qwen/qwen3-coder-30b-a3b-instruct",
    "qwen/qwen3-coder-flash", "qwen/qwen3-coder-next", "qwen/qwen2.5-vl-72b-instruct",
    "qwen/qwen3-vl-235b-a22b-instruct", "qwen/qwen3-vl-30b-a3b-instruct",
    "qwen/qwen3-vl-30b-a3b-thinking", "qwen/qwen3-vl-8b-instruct",
    "qwen/qwen3.8-omni-flash",
    "moonshotai/kimi-k2.7-code", "openai/gpt-5.1-codex", "openai/gpt-5.1-codex-max",
    "openai/gpt-5.1-codex-mini", "openai/gpt-5.2-codex", "openai/gpt-5.3-codex",
    "recursive/flint-v1.0", "reflection/beam-1.0-501b-a23b", "rekaai/reka-edge", "rekaai/reka-flash-3",
    "relace/relace-apply-3", "relace/relace-search", "ricursiveai/ripple-65b-preview",
    "sakana/fugu-max", "sakana/fugu-ultra", "sakana/fugu-ultra-v2", "scaledown/extract", "scaledown/summarize",
    "stepfun/step-3.5-flash", "stepfun/step-3.7-flash", "stepfun/step-5-preview",
    "tencent/hunyuan-a13b-instruct", "tencent/hy-mt2-1.8b", "tencent/hy-mt2-30b-a3b",
    "tencent/hy-mt2-7b", "tencent/hy3", "tencent/hy3-preview", "tencent/hy4", "tencent/hy4-preview",
    "thinkingmachines/inkling", "thinkingmachines/inkling-2-small", "thinkingmachines/inkling-2-small:free",
    "thinkingmachines/inkling-small", "thinkingmachines/inkling-small:batch", "typesafe/jev-router",
    "unbiased/pareto-26.10", "unbiased/pareto-26.10-preview", "unbiased/pareto-26.9",
    "upstage/solar-mini4", "writer/palmyra-x5",
    "z-ai/glm-4.5v", "z-ai/glm-4.6v", "z-ai/glm-5v-turbo", "z-ai/glm-5.3-flash:batch",
    "z-ai/glm-5.3:batch",
})


class BackendError(RuntimeError):
    pass


class KeyRejected(BackendError):
    # One key of a pool was refused. until is when it may be tried again; the pool moves to the next key.
    def __init__(self, message, until):
        super().__init__(message)
        self.until = until


def _next_utc_midnight(now):
    return (int(now) // 86400 + 1) * 86400


def read_config(config):
    # (system_text, temperature, thinking_on, reasoning_level) from a genai-style GenerateContentConfig.
    system = getattr(config, "system_instruction", None) if config is not None else None
    if system is not None and not isinstance(system, str):
        system = "".join(getattr(p, "text", "") or "" for p in (getattr(system, "parts", None) or []))
    temperature = getattr(config, "temperature", None) if config is not None else None
    tc = getattr(config, "thinking_config", None) if config is not None else None
    thinking = bool(getattr(tc, "include_thoughts", False)) if tc is not None else False
    level = getattr(tc, "thinking_level", None) if tc is not None else None
    reasoning = str(getattr(level, "value", level) or "").lower()
    if reasoning not in ("low", "medium", "high"):
        reasoning = "low"
    return (system or None), temperature, thinking, reasoning


def read_max_tokens(config):
    # Optional max_output_tokens from a genai-style GenerateContentConfig, or None.
    val = getattr(config, "max_output_tokens", None) if config is not None else None
    try:
        n = int(val)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def contents_to_messages(contents):
    # genai Content list -> [{'role': 'user'|'assistant', 'content': text}].
    out = []
    for c in contents or []:
        role = "assistant" if getattr(c, "role", "user") == "model" else "user"
        text = "".join(getattr(p, "text", "") or "" for p in (getattr(c, "parts", None) or []))
        out.append({"role": role, "content": text})
    return out


def usage_obj(prompt=None, completion=None, total=None, cached=None):
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    return SimpleNamespace(prompt_token_count=prompt, candidates_token_count=completion,
                           total_token_count=total, cached_content_token_count=cached)


def cached_from_usage(u):
    # Cached prompt tokens, from whichever field the provider uses. None when it reports nothing.
    if not isinstance(u, dict):
        return None
    if u.get("prompt_cache_hit_tokens") is not None:          # DeepSeek
        return u["prompt_cache_hit_tokens"]
    details = u.get("prompt_tokens_details")                  # OpenAI-style servers, e.g. vLLM
    if isinstance(details, dict):
        return details.get("cached_tokens")
    return None


class ThinkSplitter:
    # Splits inline <think>...</think> reasoning out of answer text. Local servers often inline it.
    # Handles tags split across stream chunks.
    OPEN = "<think>"
    CLOSE = "</think>"

    def __init__(self):
        self.inside = False
        self.pending = ""

    def feed(self, piece):
        s = self.pending + piece
        self.pending = ""
        answer, thought = [], []
        while s:
            tag = self.CLOSE if self.inside else self.OPEN
            i = s.find(tag)
            if i >= 0:
                (thought if self.inside else answer).append(s[:i])
                s = s[i + len(tag):]
                self.inside = not self.inside
                continue
            keep = 0
            for k in range(min(len(tag) - 1, len(s)), 0, -1):
                if tag.startswith(s[-k:]):
                    keep = k
                    break
            body = s[:len(s) - keep]
            self.pending = s[len(s) - keep:]
            (thought if self.inside else answer).append(body)
            s = ""
        return "".join(answer), "".join(thought)

    def flush(self):
        rest, self.pending = self.pending, ""
        return ("", rest) if self.inside else (rest, "")


# ---------------------------------------------------------------- OpenAI-style (DeepSeek, local)

class OpenAIStyleClient:
    # Chat completions over HTTP. style 'deepseek' or 'local' decides how thinking is switched.

    def __init__(self, label, base_url, api_key, style):
        self.label = label
        self.base = (base_url or "").rstrip("/")
        # api_key may be one key or a list. A list is a pool for style 'openrouter': a key that hits its limit is
        # skipped until the limit resets, and the call is retried on the next key.
        keys = [api_key] if isinstance(api_key, str) else list(api_key or [])
        self.keys = [k for k in keys if k]
        self.api_key = self.keys[0] if self.keys else ""
        self._cool = {}               # key -> time it may be used again
        self._pool_lock = threading.Lock()
        self.style = style
        self.chats = _OpenAIChats(self)
        self._models = None           # (fetched_at, [ids]) for style 'openrouter'
        self._down_until = 0          # style 'openrouter': no model list is fetched again before this time
        self._free_lock = threading.Lock()
        self._http = None
        try:
            import httpx
            self._http = httpx.Client(timeout=TIMEOUT)
        except Exception:
            self._http = None

    def headers(self, key=None):
        h = {"Content-Type": "application/json"}
        key = self.api_key if key is None else key
        if key:
            h["Authorization"] = "Bearer " + key
        return h

    def thinking_fields(self, enabled, reasoning="low"):
        if self.style == "deepseek":
            fields = {"thinking": {"type": "enabled" if enabled else "disabled"}}
            if enabled:
                fields["reasoning_effort"] = reasoning if reasoning in ("low", "medium", "high") else "low"
            return fields
        if self.style == "openrouter":
            # Sent only when thinking is on: many free models take no reasoning field at all.
            if not enabled:
                return {}
            return {"reasoning": {"effort": reasoning if reasoning in ("low", "medium", "high") else "low"}}
        return {"chat_template_kwargs": {"enable_thinking": bool(enabled)}}

    def open(self, path, body=None, method="POST", timeout=TIMEOUT, keyless=False):
        if self.style != "openrouter" or keyless:
            return self._open_once(path, body, method, timeout, "" if keyless else self.api_key)
        return self._open_pooled(path, body, method, timeout)

    # Tries each key that is not cooling down, in order. A key that is refused for its limit, or as bad, is parked and
    # the next one is tried. Only when every key is parked does the call fail.
    def _open_pooled(self, path, body, method, timeout):
        last = None
        tried = set()
        while True:
            with self._pool_lock:
                now = time.time()
                ready = [k for k in self.keys if k not in tried and self._cool.get(k, 0) <= now]
                key = ready[0] if ready else None
            if key is None:
                break
            tried.add(key)
            try:
                return self._open_once(path, body, method, timeout, key)
            except KeyRejected as err:
                last = err
                with self._pool_lock:
                    self._cool[key] = err.until
        if last is not None:
            raise BackendError(f"{self.label}: every key has reached its limit ({last})") from None
        raise BackendError(f"{self.label}: every key is cooling down after reaching its limit")

    def _open_once(self, path, body, method, timeout, key):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = self.headers(key)
        if self._http is not None:
            return self._open_httpx(path, data, headers, method, timeout)
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
            finally:
                e.close()
            self._raise_http_error(e.code, detail)
        except (urllib.error.URLError, OSError) as e:
            raise BackendError(f"{self.label} is unreachable ({e.__class__.__name__})") from None

    def _raise_http_error(self, code, detail):
        if self.style == "openrouter" and code in (401, 402, 403, 429):
            now = time.time()
            low = detail.lower()
            if code == 429:
                # The daily free limit resets at midnight UTC. A per-minute limit clears within a minute.
                daily = "per-day" in low or "per day" in low or "daily" in low
                until = _next_utc_midnight(now) if daily else now + 60
            else:
                until = now + 3600    # a bad key or one out of credit is retried in an hour
            raise KeyRejected(f"HTTP {code}: {detail[:120]}", until) from None
        raise BackendError(f"{self.label} answered HTTP {code}: {detail}") from None

    def _open_httpx(self, path, data, headers, method, timeout):
        # Pooled HTTP/TLS connection wrapper matching urllib's context-manager + read()/iter-lines interface.
        import httpx
        url = self.base + path
        try:
            cm = self._http.stream(method, url, content=data, headers=headers, timeout=timeout)
            resp = cm.__enter__()
        except httpx.HTTPError as e:
            raise BackendError(f"{self.label} is unreachable ({e.__class__.__name__})") from None
        if resp.status_code >= 400:
            try:
                detail = resp.read().decode("utf-8", "replace")[:300]
            finally:
                cm.__exit__(None, None, None)
            self._raise_http_error(resp.status_code, detail)

        class _StreamResp:
            def __enter__(self_r):
                return self_r

            def __exit__(self_r, exc_type, exc, tb):
                cm.__exit__(exc_type, exc, tb)

            def read(self_r):
                return resp.read()

            def __iter__(self_r):
                for line in resp.iter_lines():
                    yield (line + "\n").encode("utf-8")

        return _StreamResp()

    # Every OpenRouter text model that costs nothing for both prompt and reply. The list is reused for
    # OPENROUTER_LIST_TTL seconds. OpenRouter counts as off when it cannot be reached or when every key is spent
    # or refused: then the picker lists no OpenRouter models at all, and the check is retried after OPENROUTER_DOWN_RETRY.
    def _all_keys_parked(self, now):
        # True when keys are set and every one of them is cooling down after a limit or a refusal.
        if not self.keys:
            return False
        with self._pool_lock:
            return all(self._cool.get(k, 0) > now for k in self.keys)

    def _openrouter_models(self):
        with self._free_lock:
            now = time.time()
            if self._models and now - self._models[0] < OPENROUTER_LIST_TTL:
                return list(self._models[1])
            if now < self._down_until or self._all_keys_parked(now):
                return []
            # With keys set, the list is fetched with them: a key can expose models (and pricing) that an anonymous
            # request does not, and a key that is spent or refused means the chats cannot run either, so nothing is
            # listed. The anonymous catalogue is used only when no key is configured.
            data = None
            try:
                if self.keys:
                    with self.open("/models", method="GET", timeout=OPENROUTER_LIST_TIMEOUT) as r:
                        data = json.loads(r.read().decode("utf-8"))
                else:
                    with self.open("/models", method="GET", timeout=OPENROUTER_LIST_TIMEOUT, keyless=True) as r:
                        data = json.loads(r.read().decode("utf-8"))
            except (BackendError, ValueError):
                data = None
            if not isinstance(data, dict):
                self._down_until = now + OPENROUTER_DOWN_RETRY
                return []
            ids = []
            for m in data.get("data", []):
                if not isinstance(m, dict) or not m.get("id"):
                    continue
                out = (m.get("architecture") or {}).get("output_modalities")
                # Chat replies are text. A model that also makes audio or images (music and image models) is left out.
                if isinstance(out, list) and out and set(out) != {"text"}:
                    continue
                low = str(m.get("id") or "").lower()
                # Drop models that are not suited to roleplay: safety/guard models, speech models and the small
                # Liquid LFM models. Both their paid and free variants are skipped.
                if any(tag in low for tag in ("lfm", "guard", "safeguard", "moderation", "safety",
                                             "whisper", "tts", "audio", "embedding", "rerank", "fable")):
                    continue
                # Aion-Labs ships one dedicated roleplay model; keep that, drop the generic chat ones.
                if low.startswith("aion-labs/") and "aion-rp" not in low:
                    continue
                # Drop the Dots preview model.
                if "dots-3-note-preview" in low or "dots-studio" in low:
                    continue
                # Drop visual-reasoning and coding-reasoning models that are not for roleplay.
                if low.startswith("elorian/glimpse") or low.startswith("fireworks/ember-1"):
                    continue
                # Drop the older Gemma 2 family.
                if low.startswith("google/gemma-2-"):
                    continue
                # Drop IBM Granite 4.2 8B and the InclusionAI Ling family.
                if low.startswith("ibm-granite/granite-4.2-8b"):
                    continue
                if low.startswith("inclusionai/ling-"):
                    continue
                if low.split(":")[0] in _OPENROUTER_BLOCKED_EXACT:
                    continue
                # Drop the code-focused Cohere model and batch-only variants, which are not for live chat.
                if "north-mini-code" in low:
                    continue
                if low.endswith(":batch"):
                    continue
                # Amazon models are not kept.
                if low.startswith("amazon/"):
                    continue
                # Baidu and ByteDance models are not kept.
                if low.startswith("baidu/") or low.startswith("bytedance-seed/") or low.startswith("bytedance/"):
                    continue
                # Older Gemini 2.x models are not kept.
                if low.startswith("google/gemini-2."):
                    continue
                # Gemini preview models are not kept.
                if low.startswith("google/gemini-") and "preview" in low:
                    continue
                # Anthropic: only newer models (5.x and up) are kept.
                if low.startswith("anthropic/"):
                    mm = _MODEL_VER_RE.search(low)
                    ver = float(mm.group(1)) if mm else 0.0
                    if ver < 5.0:
                        continue
                ids.append(m["id"])
            ids.sort()
            self._models = (now, ids)
            return list(ids)

    def model_names(self):
        if self.style == "deepseek":
            return list(DEEPSEEK_MODELS)
        if self.style == "openrouter":
            return self._openrouter_models()
        try:
            with self.open("/models", method="GET", timeout=OPENROUTER_LIST_TIMEOUT) as r:
                data = json.loads(r.read().decode("utf-8"))
            return [m["id"] for m in data.get("data", []) if isinstance(m, dict) and m.get("id")]
        except BackendError:
            return []


def _is_zero_price(value):
    # OpenRouter sends prices as strings such as "0" or "0.0000015"; a missing price is not treated as free.
    try:
        return value is not None and float(value) == 0.0
    except (TypeError, ValueError):
        return False


class _OpenAIChats:
    def __init__(self, client):
        self.client = client

    def create(self, model=None, history=None, config=None):
        return OpenAIStyleChat(self.client, model, history, config)


class OpenAIStyleChat:
    def __init__(self, client, model, history, config):
        self.client = client
        self.model = model
        self.system, self.temperature, self.thinking, self.reasoning = read_config(config)
        self.max_tokens = read_max_tokens(config)
        self.history = contents_to_messages(history)

    def _body(self, text, stream):
        msgs = ([{"role": "system", "content": self.system}] if self.system else [])
        msgs += self.history + [{"role": "user", "content": text}]
        body = {"model": self.model, "messages": msgs, "stream": stream}
        if self.temperature is not None:
            body["temperature"] = self.temperature
        if self.max_tokens is not None:
            body["max_tokens"] = self.max_tokens
        body.update(self.client.thinking_fields(self.thinking, self.reasoning))
        if stream:
            body["stream_options"] = {"include_usage": True}
        return body

    def _remember(self, user_text, answer):
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": answer})

    def send_message(self, text):
        with self.client.open("/chat/completions", self._body(text, False)) as r:
            data = json.loads(r.read().decode("utf-8"))
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        answer = msg.get("content") or ""
        thought = msg.get("reasoning_content") or msg.get("reasoning") or ""
        if self.client.style in ("local", "openrouter") and "<think>" in answer:
            sp = ThinkSplitter()
            a, t = sp.feed(answer)
            a2, t2 = sp.flush()
            answer, thought = a + a2, t + t2
        self._remember(text, answer)
        u = data.get("usage") or {}
        return SimpleNamespace(text=answer or None, thought=(thought if self.thinking else ""),
                               usage_metadata=usage_obj(u.get("prompt_tokens"), u.get("completion_tokens"),
                                                        u.get("total_tokens"), cached_from_usage(u)))

    def send_message_stream(self, text):
        use_tags = self.client.style in ("local", "openrouter")
        sp = ThinkSplitter()
        answer_parts, usage = [], None
        with self.client.open("/chat/completions", self._body(text, True)) as r:
            for raw in r:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    event = json.loads(payload)
                except ValueError:
                    continue
                if event.get("usage"):
                    u = event["usage"]
                    usage = usage_obj(u.get("prompt_tokens"), u.get("completion_tokens"), u.get("total_tokens"),
                                      cached_from_usage(u))
                choices = event.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                answer_piece = delta.get("content") or ""
                thought_piece = delta.get("reasoning_content") or delta.get("reasoning") or ""
                if use_tags and answer_piece:
                    answer_piece, inline = sp.feed(answer_piece)
                    thought_piece += inline
                if answer_piece:
                    answer_parts.append(answer_piece)
                if thought_piece and self.thinking:
                    yield SimpleNamespace(text=None, thought=thought_piece, usage_metadata=None)
                if answer_piece:
                    yield SimpleNamespace(text=answer_piece, thought=None, usage_metadata=None)
        if use_tags:
            tail_answer, tail_thought = sp.flush()
            if tail_answer:
                answer_parts.append(tail_answer)
                yield SimpleNamespace(text=tail_answer, thought=None, usage_metadata=None)
            if tail_thought and self.thinking:
                yield SimpleNamespace(text=None, thought=tail_thought, usage_metadata=None)
        self._remember(text, "".join(answer_parts))
        yield SimpleNamespace(text=None, thought=None, usage_metadata=usage)


# ---------------------------------------------------------------- Claude Code (print mode)

class ClaudeCodeClient:
    # Runs the local `claude` CLI once per message, with no tools. workdir must be an empty folder:
    # Claude Code loads project instruction files from its working directory.
    label = "claude"
    style = "claude"

    def __init__(self, exe, workdir):
        self.exe = exe
        self.workdir = workdir
        self.chats = _ClaudeChats(self)

    def model_names(self):
        return list(CLAUDE_MODELS)


class _ClaudeChats:
    def __init__(self, client):
        self.client = client

    def create(self, model=None, history=None, config=None):
        return ClaudeCodeChat(self.client, model, history, config)


class ClaudeCodeChat:
    def __init__(self, client, model, history, config):
        self.client = client
        self.model = model
        self.system, self.temperature, self.thinking, self.reasoning = read_config(config)
        self.history = contents_to_messages(history)

    def _prompt(self, text):
        # System instructions are passed via --system-prompt-file, so do not duplicate them in stdin.
        parts = []
        if self.history:
            convo = "\n\n".join(("User: " if m["role"] == "user" else "Assistant: ") + m["content"]
                                for m in self.history)
            parts.append("Earlier conversation:\n" + convo)
        parts.append("Reply only in character to the latest message below.\n\nUser: " + text)
        return "\n\n".join(parts)

    def _run(self, text):
        # system text goes in a file (line breaks in command-line arguments break through claude.cmd).
        # --setting-sources "" keeps the personal project instructions and settings out of roleplay replies.
        import os
        import tempfile
        fd, sys_path = tempfile.mkstemp(suffix=".txt", prefix="rp_sys_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(self.system or "You are a roleplay character. Stay in character and reply in character.")
        cmd = [self.client.exe, "-p", "--model", self.model, "--tools", "", "--no-session-persistence",
               "--setting-sources", "", "--system-prompt-file", sys_path,
               "--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    cwd=self.client.workdir, text=True, encoding="utf-8", errors="replace")
            stderr_chunks = []

            def _drain_stderr():
                try:
                    for chunk in iter(lambda: proc.stderr.read(4096), ""):
                        stderr_chunks.append(chunk)
                        if len(stderr_chunks) > 32:
                            del stderr_chunks[:-16]
                except Exception:
                    pass

            err_thread = threading.Thread(target=_drain_stderr, daemon=True)
            err_thread.start()
            try:
                proc.stdin.write(self._prompt(text))
                proc.stdin.close()
            except BrokenPipeError:
                pass
            finished = False
            try:
                for line in proc.stdout:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
                finished = True
            finally:
                if not finished and proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                else:
                    rc = proc.wait(timeout=60)
                    err_thread.join(timeout=2)
                    if rc != 0:
                        err = "".join(stderr_chunks).strip()
                        raise BackendError(f"claude exited with code {rc}: {err[-300:]}")
                for pipe in (proc.stdout, proc.stderr):
                    try:
                        if pipe:
                            pipe.close()
                    except OSError:
                        pass
        finally:
            try:
                os.remove(sys_path)
            except OSError:
                pass


    def send_message(self, text):
        answer, usage = "", None
        for ev in self._run(text):
            if ev.get("type") == "result":
                answer = ev.get("result") or answer
                usage = ev.get("usage") or usage
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
        return SimpleNamespace(text=answer or None, thought="", usage_metadata=_claude_usage(usage))

    def send_message_stream(self, text):
        parts, usage = [], None
        for ev in self._run(text):
            if ev.get("type") == "stream_event":
                event = ev.get("event") or {}
                if event.get("type") == "content_block_delta":
                    delta = event.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        parts.append(delta["text"])
                        yield SimpleNamespace(text=delta["text"], thought=None, usage_metadata=None)
                    elif delta.get("type") == "thinking_delta" and delta.get("thinking") and self.thinking:
                        yield SimpleNamespace(text=None, thought=delta["thinking"], usage_metadata=None)
            elif ev.get("type") == "result":
                usage = ev.get("usage") or usage
                if not parts and ev.get("result"):
                    parts.append(ev["result"])
                    yield SimpleNamespace(text=ev["result"], thought=None, usage_metadata=None)
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": "".join(parts)}]
        yield SimpleNamespace(text=None, thought=None, usage_metadata=_claude_usage(usage))


def _claude_usage(usage):
    # Anthropic reports cache reads and writes apart from input_tokens; the prompt total adds them back.
    if not isinstance(usage, dict):
        return None
    read = usage.get("cache_read_input_tokens") or 0
    write = usage.get("cache_creation_input_tokens") or 0
    prompt = (usage.get("input_tokens") or 0) + read + write
    return usage_obj(prompt, usage.get("output_tokens"), None, read)


# ---------------------------------------------------------------- usage of DeepSeek calls

# What one cached DeepSeek prompt token counts for against the token budget, against 1 for every other token.
CACHED_TOKEN_BUDGET_WEIGHT = 0.05
# What one output token counts for against the token budget. DeepSeek output costs about four times an uncached input
# token on deepseek-flash and three times on deepseek-v4-pro; every other model's output counts at twice an input token.
OUTPUT_BUDGET_WEIGHT = 2.0


def deepseek_output_weight(model):
    # Pro is three times, every other DeepSeek model (flash, and the older names that now bill at the flash price) four.
    return 3.0 if "pro" in str(model or "").lower() else 4.0


def budget_tokens(prompt, cached, output, model):
    # The tokens one call counts against a quota: uncached input at 1, cached input at its weight, output at its weight.
    # prompt includes the cached part, as the provider reports it. model is the model name the call went to.
    deepseek = str(model or "").startswith("deepseek:")
    cached = min(int(cached or 0), int(prompt or 0))
    cached_weight = CACHED_TOKEN_BUDGET_WEIGHT if deepseek else 1.0
    output_weight = deepseek_output_weight(model) if deepseek else OUTPUT_BUDGET_WEIGHT
    return round((int(prompt or 0) - cached) + cached * cached_weight + int(output or 0) * output_weight)

def with_usage(client, sink):
    # A view of client that reports every DeepSeek call to sink(model, figures, seconds), as the call returns.
    # figures holds input_tokens, cached_tokens, output_tokens and tokens. Other models pass through unchanged,
    # so each call site uses the view exactly like the client, and no call site has to count its own tokens.
    return UsageClient(client, sink)


class UsageClient:
    def __init__(self, client, sink):
        self._client = client
        self._sink = sink
        self.chats = _UsageChats(self)

    def __getattr__(self, name):
        return getattr(self._client, name)


class _UsageChats:
    def __init__(self, view):
        self.view = view

    def create(self, **kwargs):
        chat = self.view._client.chats.create(**kwargs)
        model = kwargs.get("model") or ""
        if model.startswith("deepseek:"):
            return _UsageChat(chat, self.view._sink, model)
        return chat


class _UsageChat:
    def __init__(self, chat, sink, model):
        self._chat = chat
        self._sink = sink
        self._model = model

    def __getattr__(self, name):
        return getattr(self._chat, name)

    def send_message(self, *args, **kwargs):
        start = time.time()
        resp = self._chat.send_message(*args, **kwargs)
        self._report(getattr(resp, "usage_metadata", None), time.time() - start)
        return resp

    def send_message_stream(self, *args, **kwargs):
        # The usage arrives on the last chunk the provider sends, so the figures are read as the chunks pass.
        start = time.time()
        usage = None
        try:
            for chunk in self._chat.send_message_stream(*args, **kwargs):
                found = getattr(chunk, "usage_metadata", None)
                if found is not None:
                    usage = found
                yield chunk
        finally:
            self._report(usage, time.time() - start)

    def _report(self, usage, seconds):
        # A call that reports nothing is not counted. Cached tokens are part of the prompt, never more than it.
        if usage is None:
            return
        prompt = int(getattr(usage, "prompt_token_count", None) or 0)
        cached = min(int(getattr(usage, "cached_content_token_count", None) or 0), prompt)
        output = int(getattr(usage, "candidates_token_count", None) or 0)
        total = int(getattr(usage, "total_token_count", None) or 0) or prompt + output
        if not (prompt or output or total):
            return
        # The token budget counts a cached prompt token at a tenth of a new one. The input, cached and output columns
        # keep the raw counts, so the stats page still shows what was sent.
        counted = budget_tokens(prompt, cached, output, self._model)
        self._sink(self._model, {"input_tokens": prompt, "cached_tokens": cached,
                                 "output_tokens": output, "tokens": counted}, round(seconds, 3))


# ---------------------------------------------------------------- Opencode (local CLI, free models)
class OpencodeClient:
    label = "opencode"
    style = "opencode"
    OPENCODE_LIST_TTL = 900
    OPENCODE_EXHAUSTED_TTL = 900

    def __init__(self, exe="opencode"):
        self.exe = exe or "opencode"
        self.chats = _OpencodeChats(self)
        self._models = None
        self._models_at = 0.0
        self._models_lock = threading.Lock()
        self._exhausted = {}   # model -> time it may be tried again
        self.server = _OpencodeServer(self.exe)   # chat calls go through this; model listing still runs the CLI

    def _run_models(self):
        ids = []
        try:
            with OPENCODE_LOCK:
                proc = subprocess.run([self.exe, "models"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                      timeout=30, errors="replace")
            for line in (proc.stdout or "").splitlines():
                line = line.strip()
                if line.startswith("opencode/"):
                    ids.append(line)
        except (OSError, subprocess.SubprocessError):
            pass
        return sorted(set(ids))

    def _raw_models(self):
        now = time.time()
        if self._models is not None and now - self._models_at < self.OPENCODE_LIST_TTL:
            return list(self._models)
        ids = self._run_models()
        self._models = ids
        self._models_at = now
        return list(ids)

    def model_names(self):
        with self._models_lock:
            now = time.time()
            ids = self._raw_models()
            return [m for m in ids if self._exhausted.get(m, 0) <= now]

    def mark_exhausted(self, model):
        if model:
            with self._models_lock:
                self._exhausted[model] = time.time() + self.OPENCODE_EXHAUSTED_TTL

    def next_free_model(self, exclude=()):
        # The first free model (its id ends in -free) that is not out of quota and not in exclude, or None.
        for m in self.model_names():
            if m.endswith("-free") and m not in exclude:
                return m
        return None

    def probe_models(self):
        # A tiny request against every model. Returns {id: True/False}; failures are marked
        # exhausted so they leave the picker until the cooldown passes.
        with self._models_lock:
            ids = self._raw_models()
        out = {}
        for mid in ids:
            ok = self._probe_ok(mid)
            out[mid] = ok
            if ok:
                with self._models_lock:
                    self._exhausted.pop(mid, None)
            else:
                self.mark_exhausted(mid)
        return out


    def _probe_ok(self, mid):
        # True when the model answers with text. The shared server runs the probe while it is up: a CLI `opencode run`
        # stalls while the server holds opencode's database, so the CLI is used only when the server will not start.
        try:
            self.server.ensure()
        except BackendError:
            return self._probe_cli(mid)
        try:
            with OPENCODE_LOCK:
                msg = self.server.run("ping", mid, timeout=60)
        except (OSError, subprocess.SubprocessError, ValueError, OpencodeQuota):
            return False
        info = msg.get("info") or {}
        text = "".join((part.get("text") or "") for part in (msg.get("parts") or []) if part.get("type") == "text")
        return bool(text.strip()) and not info.get("error")

    def _probe_cli(self, mid):
        with tempfile.TemporaryDirectory(prefix="miso-opencode-") as work:
            try:
                with OPENCODE_LOCK:
                    proc = subprocess.run([self.exe, "run", "ping", "-m", mid, "--format", "json", "--pure", "--dir", work],
                                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
                                          errors="replace")
                return proc.returncode == 0 and '"type":"text"' in (proc.stdout or "").replace(" ", "")
            except (OSError, subprocess.SubprocessError):
                return False


class _OpencodeChats:
    def __init__(self, client):
        self.client = client

    def create(self, model=None, history=None, config=None):
        return OpencodeChat(self.client, model, history, config)


# The message sent with the attached prompt file. -f takes a list, so the message comes before it on the command line.
OPENCODE_POINTER = "Follow the instruction in the attached file."
# opencode keeps one SQLite database for all its runs, and two runs at once fail with "database is locked". So the server
# runs one opencode call at a time, whatever chat or job asks for it.
OPENCODE_LOCK = threading.Lock()


# Log lines opencode prints at ERROR level when a model has run out of quota. With --print-logs they go to stderr. After
# such an error the CLI keeps retrying and prints nothing more, so the run is watched and stopped at the first one.
QUOTA_TAGS = ("usage limit", "quota", "rate limit", "ratelimit", "429", "no credits")
OPENCODE_POLL = 0.5   # seconds between checks of a running opencode call


class OpencodeQuota(Exception):
    # A model has run out of quota. OpencodeChat.send_message catches it and moves on to another free model.
    pass


def _quota_line(line):
    low = str(line).lower()
    return "level=error" in low and any(tag in low for tag in QUOTA_TAGS)


def _watch(cmd, timeout):
    # Runs cmd and reads its stdout and stderr as they arrive. Raises OpencodeQuota at the first quota error on stderr,
    # and subprocess.TimeoutExpired when the run is longer than timeout. Returns (stdout, stderr, returncode) otherwise.
    # stdin is closed for the run. With it inherited, opencode can wait on the parent's input and never finish.
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            errors="replace")
    out, err = [], []

    def reader(stream, sink):
        for line in iter(stream.readline, ""):
            sink.append(line)

    readers = [threading.Thread(target=reader, args=(proc.stdout, out), daemon=True),
               threading.Thread(target=reader, args=(proc.stderr, err), daemon=True)]
    for t in readers:
        t.start()
    deadline = time.time() + timeout
    try:
        while proc.poll() is None:
            if any(_quota_line(line) for line in list(err)):
                raise OpencodeQuota()
            if time.time() > deadline:
                raise subprocess.TimeoutExpired(cmd, timeout)
            time.sleep(OPENCODE_POLL)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for t in readers:
            t.join(5)
    return "".join(out), "".join(err), proc.returncode


class _OpencodeServer:
    # One `opencode serve` process, started on first use and shared by every opencode call. Each call is a short session on
    # its local HTTP API, so the CLI's start-up cost is paid once rather than on every reply. If the process dies it is
    # started again on the next call. If it will not start, OpencodeChat runs the CLI for that call instead.
    START_TIMEOUT = 30
    STOP_TIMEOUT = 10

    def __init__(self, exe):
        self.exe = exe
        self.proc = None
        self.base = ""
        self.work = ""
        self.quota_hits = 0   # quota error lines the server has logged; a running call compares it with its own start
        self._lock = threading.Lock()
        self._subs = {}                   # session id -> queue that receives that session's events
        self._listening = threading.Event()
        self._gen = 0                     # bumps on each start, so an old event reader never feeds a new call
        # Requests go to 127.0.0.1 only, so any HTTP proxy set in the environment is skipped.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        atexit.register(self.stop)

    def _free_port(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def _read_stderr(self, stream):
        # The server logs to stderr. A quota error there is counted, and a running call sees the change and stops.
        for line in iter(stream.readline, ""):
            if _quota_line(line):
                self.quota_hits += 1

    def _call(self, method, path, body=None, timeout=300):
        # One request to the server. Every call names the empty folder as its directory, as the CLI runs did.
        query = urllib.parse.urlencode({"directory": self.work})
        url = f"{self.base}{path}{'&' if '?' in path else '?'}{query}"
        data = None
        headers = {"accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["content-type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        with self._opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
        return json.loads(raw) if raw.strip() else None

    def _start(self):
        self.stop()
        self.work = tempfile.mkdtemp(prefix="miso-opencode-srv-")
        port = self._free_port()
        cmd = [self.exe, "serve", "--pure", "--print-logs", "--hostname", "127.0.0.1", "--port", str(port)]
        try:
            self.proc = subprocess.Popen(cmd, cwd=self.work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.PIPE, text=True, errors="replace")
        except (OSError, subprocess.SubprocessError) as err:
            self.stop()
            raise BackendError(f"opencode server could not start ({err.__class__.__name__})") from None
        threading.Thread(target=self._read_stderr, args=(self.proc.stderr,), daemon=True).start()
        self.base = f"http://127.0.0.1:{port}"
        deadline = time.time() + self.START_TIMEOUT
        while time.time() < deadline and self.proc.poll() is None:
            try:
                self._call("GET", "/global/health", timeout=2)
            except OSError:   # not listening yet
                time.sleep(0.2)
                continue
            self._watch_events()
            return
        self.stop()
        raise BackendError("opencode server did not answer")

    def _watch_events(self):
        # Opens the server's event stream for as long as this server runs. Streamed replies need it; if it cannot connect,
        # replies still arrive whole from the final message.
        self._gen += 1
        self._listening.clear()
        threading.Thread(target=self._read_events, args=(self._gen, self.base, self.work), daemon=True).start()
        self._listening.wait(10)

    def _read_events(self, gen, base, work):
        query = urllib.parse.urlencode({"directory": work})
        req = urllib.request.Request(f"{base}/event?{query}", headers={"accept": "text/event-stream"})
        try:
            with self._opener.open(req, timeout=None) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    try:
                        ev = json.loads(line[5:])
                    except ValueError:
                        continue
                    if ev.get("type") == "server.connected":
                        self._listening.set()
                        continue
                    sid = (ev.get("properties") or {}).get("sessionID")
                    box = self._subs.get(sid) if sid else None
                    if box is not None and gen == self._gen:
                        box.put(("event", ev))
        except (OSError, ValueError):
            pass
        finally:
            if gen == self._gen:
                self._listening.clear()

    def ensure(self):
        # Starts the server if it is not running. Raises BackendError if it cannot be started.
        with self._lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(self.STOP_TIMEOUT)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            for pipe in (proc.stdout, proc.stderr, proc.stdin):
                try:
                    if pipe:
                        pipe.close()
                except OSError:
                    pass
        if self.work:
            shutil.rmtree(self.work, ignore_errors=True)
            self.work = ""

    def _abort(self, sid):
        try:
            self._call("POST", f"/session/{sid}/abort", timeout=10)
        except OSError:
            pass

    def run(self, prompt, model, timeout=300):
        # Sends prompt as one message in a new session and returns the assistant message as a dict (info and parts). The
        # session is deleted afterwards, so each call starts from the prompt alone, as the CLI run did. Raises OpencodeQuota
        # when the server logs a quota error during the call, and subprocess.TimeoutExpired past timeout.
        self.ensure()
        provider, _, model_id = model.partition("/")
        before = self.quota_hits
        sid = self._call("POST", "/session", {"title": "miso"}, timeout=30)["id"]
        try:
            box = {}

            def send():
                try:
                    box["msg"] = self._call("POST", f"/session/{sid}/message", {
                        "model": {"providerID": provider, "modelID": model_id},
                        "parts": [{"type": "text", "text": prompt}],
                    }, timeout=timeout)
                except BaseException as err:
                    box["err"] = err

            worker = threading.Thread(target=send, daemon=True)
            worker.start()
            deadline = time.time() + timeout
            while worker.is_alive():
                if self.quota_hits != before:
                    self._abort(sid)
                    raise OpencodeQuota()
                if time.time() > deadline:
                    self._abort(sid)
                    raise subprocess.TimeoutExpired(model, timeout)
                worker.join(OPENCODE_POLL)
            if "err" in box:
                raise box["err"]
            return box["msg"] or {}
        finally:
            try:
                self._call("DELETE", f"/session/{sid}", timeout=10)
            except OSError:
                pass

    def stream(self, prompt, model, timeout=300):
        # Like run, but yields ("delta", text) for each piece of text as opencode writes it, then ("answer", message) once.
        # Raises OpencodeQuota at a quota error in the server log, and subprocess.TimeoutExpired past timeout.
        self.ensure()
        provider, _, model_id = model.partition("/")
        before = self.quota_hits
        sid = self._call("POST", "/session", {"title": "miso"}, timeout=30)["id"]
        events = queue.Queue()
        self._subs[sid] = events
        text_parts, pending = set(), {}
        try:
            def send():
                try:
                    events.put(("answer", self._call("POST", f"/session/{sid}/message", {
                        "model": {"providerID": provider, "modelID": model_id},
                        "parts": [{"type": "text", "text": prompt}],
                    }, timeout=timeout)))
                except BaseException as err:
                    events.put(("failed", err))

            threading.Thread(target=send, daemon=True).start()
            deadline = time.time() + timeout
            while True:
                if self.quota_hits != before:
                    self._abort(sid)
                    raise OpencodeQuota()
                if time.time() > deadline:
                    self._abort(sid)
                    raise subprocess.TimeoutExpired(model, timeout)
                try:
                    kind, value = events.get(timeout=OPENCODE_POLL)
                except queue.Empty:
                    continue
                if kind == "event":
                    for piece in _text_pieces(value, sid, text_parts, pending):
                        yield ("delta", piece)
                elif kind == "answer":
                    yield ("answer", value or {})
                    return
                else:
                    raise value
        finally:
            self._subs.pop(sid, None)
            try:
                self._call("DELETE", f"/session/{sid}", timeout=10)
            except OSError:
                pass


def _text_pieces(ev, sid, text_parts, pending):
    # The text an event adds to one session's reply. Only text parts count: reasoning parts are left out. A delta can arrive
    # before its part is known to be text, so it waits in pending until the part's update says what it is.
    props = ev.get("properties") or {}
    if props.get("sessionID") != sid:
        return []
    kind = ev.get("type")
    if kind == "message.part.updated":
        part = props.get("part") or {}
        pid = part.get("id")
        if pid and part.get("type") == "text":
            text_parts.add(pid)
            return pending.pop(pid, [])
        return []
    if kind == "message.part.delta" and props.get("field") == "text":
        pid, piece = props.get("partID"), props.get("delta") or ""
        if pid in text_parts:
            return [piece] if piece else []
        if pid:
            pending.setdefault(pid, []).append(piece)
    return []


class OpencodeChat:
    def __init__(self, client, model, history, config):
        self.client = client
        self.model = model or "opencode/big-pickle"
        self.system, self.temperature, self.thinking, self.reasoning = read_config(config)
        self.history = contents_to_messages(history)

    def _prompt(self, text):
        parts = []
        if self.system:
            parts.append(self.system)
        for m in self.history:
            parts.append(("User: " if m["role"] == "user" else "Assistant: ") + m["content"])
        parts.append("User: " + text)
        return "\n\n".join(parts)

    def send_message(self, text):
        # When this model runs out of quota it leaves the picker, and the same prompt goes to the next free model. The chat
        # stays on the model that answers. When no free model is left the call fails, and the caller moves to its next
        # model (the Gemini chain, for background work and for a chat whose list holds Gemini).
        tried = []
        while True:
            try:
                return self._send_once(text)
            except OpencodeQuota:
                self.client.mark_exhausted(self.model)
                tried.append(self.model)
                nxt = self.client.next_free_model(exclude=tried)
                if not nxt:
                    raise BackendError("every free opencode model has run out of quota") from None
                self.model = nxt

    def _send_once(self, text):
        prompt = self._prompt(text)
        try:
            self.client.server.ensure()
        except BackendError:
            # The server would not start, so this call runs the CLI as before.
            answer = self._send_cli(prompt)
        else:
            answer = self._send_server(prompt)
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": answer}]
        return SimpleNamespace(text=answer or None, thought="", usage_metadata=None)

    def _send_server(self, prompt):
        # One call over the shared opencode server. Returns the answer text (empty when the model sent nothing).
        try:
            with OPENCODE_LOCK:
                msg = self.client.server.run(prompt, self.model)
        except OpencodeQuota:
            raise
        except (OSError, subprocess.SubprocessError, ValueError) as err:
            raise BackendError(f"opencode is unreachable ({err.__class__.__name__})") from None
        return self._answer(msg)

    def _answer(self, msg):
        # The answer text of an assistant message from the server. Raises OpencodeQuota or BackendError when the model failed.
        msg = msg or {}
        info = msg.get("info") or {}
        answer = "".join((part.get("text") or "") for part in (msg.get("parts") or []) if part.get("type") == "text")
        failure = info.get("error")
        if not answer and failure:
            # The model failed and the server returned the reason with the message.
            data = failure.get("data") or {}
            reason = str(data.get("message") or failure.get("name") or "error")
            low = reason.lower()
            if any(tag in low for tag in QUOTA_TAGS):
                raise OpencodeQuota()
            if any(tag in low for tag in ("exceeded", "unavailable", "capacity")):
                self.client.mark_exhausted(self.model)
            raise BackendError(f"opencode failed: {reason}")
        return answer

    def _switch_model(self, tried):
        # Takes the model out of the picker after a quota error and picks the next free one. Raises when none is left.
        self.client.mark_exhausted(self.model)
        tried.append(self.model)
        nxt = self.client.next_free_model(exclude=tried)
        if not nxt:
            raise BackendError("every free opencode model has run out of quota") from None
        self.model = nxt

    def _send_cli(self, prompt):
        # The fallback: one `opencode run` per call. The prompt goes in an attached file, not on the command line: Windows caps a command line at about 32,000
        # characters, and a long chat is far longer. The message is only a pointer to the file. The run uses an empty
        # folder of its own, and --pure keeps external plugins out.
        with tempfile.TemporaryDirectory(prefix="miso-opencode-") as work:
            path = os.path.join(work, "prompt.txt")
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(prompt)
            cmd = [self.client.exe, "run", OPENCODE_POINTER, "-m", self.model, "--format", "json", "--print-logs",
                   "--pure", "--dir", work, "-f", path]
            try:
                with OPENCODE_LOCK:
                    stdout, stderr, code = _watch(cmd, 300)
            except OpencodeQuota:
                raise
            except (OSError, subprocess.SubprocessError) as err:
                raise BackendError(f"opencode is unreachable ({err.__class__.__name__})") from None
        answer = ""
        errors = []
        for line in stdout.splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("type") == "text":
                answer += (ev.get("part") or {}).get("text") or ""
            elif ev.get("type") == "error":
                # The CLI reports a failed model as an error event on stdout, with the reason in error.data.message.
                err = ev.get("error") or {}
                errors.append(str((err.get("data") or {}).get("message") or err.get("name") or "error"))
        if not answer and (code != 0 or errors):
            if any(_quota_line(line) for line in stderr.splitlines()):
                raise OpencodeQuota()
            detail = (stderr + "\n" + stdout).lower()
            if any(tag in detail for tag in ("quota", "usage limit", "rate limit", "ratelimit", "429", "exceeded",
                                             "no credits", "unavailable", "capacity")):
                self.client.mark_exhausted(self.model)
            reason = errors[0] if errors else stderr.strip()[-200:]
            raise BackendError(f"opencode exited with code {code}: {reason}")
        return answer

    def send_message_stream(self, text):
        # The reply is yielded piece by piece as opencode writes it. A quota error moves the chat to another free model, as in
        # send_message, but only before any text has been shown: text already on screen cannot be taken back, so after that
        # the reply fails. When the server will not start, the call goes through send_message and the reply comes whole.
        try:
            self.client.server.ensure()
        except BackendError:
            resp = self.send_message(text)
            if resp.text:
                yield SimpleNamespace(text=resp.text, thought=None, usage_metadata=None)
            yield SimpleNamespace(text=None, thought=None, usage_metadata=None)
            return
        prompt = self._prompt(text)
        tried = []
        while True:
            shown, answer = [], None
            try:
                with OPENCODE_LOCK:
                    for kind, value in self.client.server.stream(prompt, self.model):
                        if kind == "delta":
                            if value:
                                shown.append(value)
                                yield SimpleNamespace(text=value, thought=None, usage_metadata=None)
                        else:
                            answer = value
                final = self._answer(answer)
                break
            except OpencodeQuota:
                if shown:
                    raise BackendError("opencode ran out of quota part way through a reply") from None
                self._switch_model(tried)
            except (OSError, subprocess.SubprocessError, ValueError) as err:
                raise BackendError(f"opencode is unreachable ({err.__class__.__name__})") from None
        # The final message is the record. Any of it the stream did not send is yielded now.
        streamed = "".join(shown)
        if final.startswith(streamed) and len(final) > len(streamed):
            yield SimpleNamespace(text=final[len(streamed):], thought=None, usage_metadata=None)
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": final}]
        yield SimpleNamespace(text=None, thought=None, usage_metadata=None)


# ---------------------------------------------------------------- routing

class MultiClient:
    # Routes by model id prefix. Bare ids go to Gemini, the google-genai client.
    #
    # providers maps 'deepseek' / 'local' / 'claude' / 'openrouter' to a client, or to None when that backend is off.

    def __init__(self, gemini, providers):
        self.gemini = gemini
        self.providers = providers
        self.chats = _MultiChats(self)
        self.models = _MultiModels(self)

    def route(self, model):
        for prefix, name in PREFIXES.items():
            if (model or "").startswith(prefix):
                client = self.providers.get(name)
                if client is None:
                    raise BackendError(f"{name} is not set up on this server")
                return client, model[len(prefix):]
        return self.gemini, model


# ---------------------------------------------------------------- Gemini quota (429) memory
# A Gemini model that answers 429 is left out of every chain until its quota comes back, so the next turn goes straight
# to the next model instead of failing on the same one first. A daily limit lasts until midnight Pacific, when Google
# resets it. Any other 429 (the per-minute limits) lasts for the retry delay the error names, or a minute.
GEMINI_RPM_BLOCK = 60
GEMINI_RPM_BLOCK_MAX = 900
_QUOTA_LOCK = threading.Lock()
_QUOTA_UNTIL = {}   # bare Gemini model id -> time it may be tried again


def is_quota_error(err):
    code = getattr(err, "code", None)
    status = str(getattr(err, "status", "") or "")
    text = str(err)
    return code == 429 or status == "RESOURCE_EXHAUSTED" or "RESOURCE_EXHAUSTED" in text or text.lstrip().startswith("429")


def next_quota_reset(now=None):
    # The next midnight in Pacific time, as a timestamp.
    now = now if now is not None else time.time()
    try:
        from zoneinfo import ZoneInfo
        pacific = ZoneInfo("America/Los_Angeles")
    except Exception:
        # No tz database on this machine, so a fixed UTC-8 is at most an hour off in summer.
        pacific = datetime.timezone(datetime.timedelta(hours=-8))
    local = datetime.datetime.fromtimestamp(now, pacific)
    tomorrow = (local + datetime.timedelta(days=1)).date()
    return datetime.datetime.combine(tomorrow, datetime.time(0, 0, 5), tzinfo=pacific).timestamp()


def quota_block_until(err, now=None):
    # When a model that raised this 429 may be tried again.
    now = now if now is not None else time.time()
    text = str(err)
    if re.search(r"per.?day|daily", text, re.I):
        return next_quota_reset(now)
    found = re.search(r"retry.{0,20}?(\d+(?:\.\d+)?)\s*s", text, re.I)
    wait = float(found.group(1)) + 1 if found else GEMINI_RPM_BLOCK
    return now + min(max(wait, 1), GEMINI_RPM_BLOCK_MAX)


def note_quota_error(model, err):
    # Records the block when err is a 429. Returns True when it was.
    if not model or not is_quota_error(err):
        return False
    until = quota_block_until(err)
    with _QUOTA_LOCK:
        _QUOTA_UNTIL[model] = max(until, _QUOTA_UNTIL.get(model, 0))
    return True


def quota_blocked_until(model):
    # The time a blocked model comes back, or 0 when it is free to try.
    with _QUOTA_LOCK:
        until = _QUOTA_UNTIL.get(model, 0)
        if until and until <= time.time():
            _QUOTA_UNTIL.pop(model, None)
            return 0
        return until


def quota_blocks():
    # The models still blocked, mapping each model to the time it comes back.
    now = time.time()
    with _QUOTA_LOCK:
        return {m: t for m, t in _QUOTA_UNTIL.items() if t > now}


class _QuotaChat:
    # A Gemini chat that notes a 429 against its model before the error goes on to the caller.
    def __init__(self, chat, model):
        self._chat = chat
        self._model = model

    def __getattr__(self, name):
        return getattr(self._chat, name)

    def send_message(self, *args, **kwargs):
        try:
            return self._chat.send_message(*args, **kwargs)
        except Exception as err:
            note_quota_error(self._model, err)
            raise

    def send_message_stream(self, *args, **kwargs):
        try:
            for chunk in self._chat.send_message_stream(*args, **kwargs):
                yield chunk
        except Exception as err:
            note_quota_error(self._model, err)
            raise


class _MultiChats:
    def __init__(self, multi):
        self.multi = multi

    def create(self, model=None, history=None, config=None):
        client, bare = self.multi.route(model)
        if client is not self.multi.gemini:
            return client.chats.create(model=bare, history=history, config=config)
        until = quota_blocked_until(bare)
        if until:
            # Raised before any request, so the caller moves to its next model without spending a call.
            when = time.strftime("%H:%M", time.localtime(until))
            raise BackendError(f"{bare} is out of Gemini quota until {when}")
        return _QuotaChat(client.chats.create(model=bare, history=history, config=config), bare)


class _MultiModels:
    def __init__(self, multi):
        self.multi = multi

    def list(self):
        out = list(self.multi.gemini.models.list())
        for name, client in self.multi.providers.items():
            if client is None:
                continue
            prefix = next(p for p, n in PREFIXES.items() if n == name)
            out.extend(SimpleNamespace(name=prefix + m) for m in client.model_names())
        return out
