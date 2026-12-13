"""Bounded, sequential Ollama requests over a fixed IPv4 loopback connection."""
from array import array
import http.client
import json
import math
import os
import time

from safety import OperationError

EMBED = "embeddinggemma-2:270m"
CHAT = "gemma4:12b"
CHAT_MODELS = (CHAT, "gemma4:26b")
# Maximum response bytes and socket inactivity timeout in seconds.
LIMITS = {"tags": (2 << 20, 10), "embed": (8 << 20, 180), "chat": (512 << 10, 600)}
MAX_BATCH = 16
MAX_WIDTH = 65536


class UnavailableModel(OperationError):
    def __init__(self, tag, reason):
        self.tag = tag
        super().__init__(f"{tag} {reason}. Check the local inventory with "
                         "OLLAMA_HOST=127.0.0.1:11434 ollama list.")


def chat_model(tag=None):
    if tag is None:
        tag = os.environ.get("REPOMIND_CHAT_MODEL", CHAT)
    if tag not in CHAT_MODELS:
        raise OperationError("REPOMIND_CHAT_MODEL must be gemma4:12b or gemma4:26b")
    return tag


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def invalid_constant(_):
    raise ValueError


def api(route, payload=None):
    if route not in LIMITS or (route == "tags") != (payload is None):
        raise OperationError("Invalid local model request")
    limit, timeout = LIMITS[route]
    body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode() if payload else None
    if body is not None and len(body) > 512 << 10:
        raise OperationError("Reduce the model input size")
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=5)
    try:
        conn.connect()
        conn.sock.settimeout(timeout)
        deadline = time.monotonic() + timeout
        conn.request("GET" if route == "tags" else "POST", "/api/" + route, body,
                     {"Content-Type": "application/json", "Accept": "application/json"})
        with conn.getresponse() as reply:
            if reply.status != 200:
                raise OperationError(f"Local Ollama /api/{route} returned {reply.status}. Check models and input size.")
            if reply.headers.get_content_type() != "application/json":
                raise OperationError("Expected JSON from the local Ollama server")
            declared = reply.getheader("Content-Length")
            if declared is not None and (not declared.isdecimal() or int(declared) > limit):
                raise OperationError("Invalid or excessive Ollama response length")
            raw = bytearray()
            while True:
                part = reply.read1(min(65536, limit + 1 - len(raw)))
                if time.monotonic() > deadline:
                    raise TimeoutError
                if not part:
                    break
                raw.extend(part)
                if len(raw) > limit:
                    raise OperationError("Ollama response exceeded the size limit")
            if declared is not None and len(raw) != int(declared):
                raise OperationError("Incomplete Ollama response")
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields,
                            parse_constant=invalid_constant)
        if not isinstance(result, dict) or "error" in result:
            raise OperationError("Ollama returned an invalid result. Check local models")
        return result
    except OperationError:
        raise
    except TimeoutError as exc:
        raise OperationError(f"Local Ollama /api/{route} timed out. Check server load") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise OperationError("Cannot complete request to local Ollama on 127.0.0.1:11434") from exc
    except (ValueError, RecursionError) as exc:
        raise OperationError("Malformed JSON or headers from local Ollama") from exc
    finally:
        conn.close()


def check(chat=False, *, model=None):
    tags = (EMBED, chat_model(model)) if chat else (EMBED,)
    models = api("tags").get("models")
    if not isinstance(models, list):
        raise OperationError("Invalid local model inventory")
    local = {}
    for item in models:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or item["name"] in local:
            raise OperationError("Invalid or duplicate local model entry")
        local[item["name"]] = item
    for tag in tags:
        item = local.get(tag)
        if item is None:
            raise UnavailableModel(tag, "is missing from the local Ollama server")
        if item.get("remote_host") or item.get("remote_model"):
            raise UnavailableModel(tag, "is marked remote and cannot be used")
        digest = item.get("digest")
        if not isinstance(digest, str) or not digest.strip() or len(digest) > 256:
            raise UnavailableModel(tag, "has an invalid local digest")
    return local[EMBED]["digest"]


def select_chat(preferred=None):
    """Only chat may step down to the default local model. Probes and comparisons are strict."""
    tag = chat_model(preferred)
    try:
        check(chat=True, model=tag)
    except UnavailableModel as exc:
        if tag == CHAT or exc.tag != tag:
            raise
        try:
            check(chat=True, model=CHAT)
        except UnavailableModel as other:
            raise OperationError(f"No usable local chat model. {exc} {other}") from other
        return CHAT
    return tag


def embed(inputs, *, release=False):
    if (not isinstance(inputs, list) or not 1 <= len(inputs) <= MAX_BATCH
            or any(not isinstance(s, str) or not s.strip() for s in inputs)):
        raise OperationError("Use 1–16 nonempty embedding inputs")
    response = api("embed", {"model": EMBED, "input": inputs, "truncate": False,
                             "keep_alive": 0 if release else "2m"})
    vectors = response.get("embeddings")
    if response.get("model", EMBED) != EMBED or not isinstance(vectors, list) or len(vectors) != len(inputs):
        raise OperationError("Embedding model or count mismatch")
    results = []
    for vec in vectors:
        if (not isinstance(vec, list) or not 1 <= len(vec) <= MAX_WIDTH
                or len(vec) != len(vectors[0]) or any(type(x) not in (float, int) for x in vec)):
            raise OperationError("Invalid embedding shape or value")
        try:
            norm = math.hypot(*vec)
        except OverflowError as exc:
            raise OperationError("Invalid embedding magnitude") from exc
        if not norm or not math.isfinite(norm):
            raise OperationError("Invalid vector")
        results.append(array("f", (x / norm for x in vec)).tobytes())
    return results


def chat(messages, *, schema=None, warm=False, stats=None, model=None):
    # Gemma can otherwise spend the output budget on thinking. Only accept
    # final assistant text, even if the server ignores the thinking control.
    tag = chat_model(model)
    payload = {"model": tag, "stream": False, "think": False,
        "keep_alive": "60s" if warm else 0, "messages": messages,
        "options": {"num_ctx": 16384, "num_predict": 2200 if schema else 1400, "temperature": 0}}
    if schema:
        payload["format"] = schema
    response = api("chat", payload)
    if stats is not None:
        # Aggregate only numeric server counters. Never retain requests or replies.
        for key in ("load_duration", "prompt_eval_duration", "eval_duration", "eval_count"):
            value = response.get(key)
            if type(value) is int and 0 <= value < 10**15:
                stats[key] = stats.get(key, 0) + value
    if response.get("model", tag) != tag:
        raise OperationError("Chat model mismatch. Check the installed " + tag + " tag")
    if response.get("done") is not True:
        raise OperationError("Ollama did not confirm chat completion. Check the local server version")
    if response.get("done_reason") == "length":
        raise OperationError("Gemma reached a token limit. Retry doctor or reduce --top for ask")
    message = response.get("message")
    if not isinstance(message, dict) or message.get("role", "assistant") != "assistant":
        raise OperationError("Ollama returned no valid assistant message. Check the local server version")
    if message.get("tool_calls"):
        raise OperationError("Unexpected tool request from Gemma. RepoMind cannot execute tools")
    content = message.get("content")
    if content is None or (isinstance(content, str) and not content.strip()):
        if message.get("thinking"):
            raise OperationError("Gemma returned thinking without a final answer. Check Ollama and model versions")
        raise OperationError("Gemma returned empty chat content. Check the local model and server logs")
    if not isinstance(content, str) or len(content) > 32000:
        raise OperationError("Invalid chat content type or length. Check the local model")
    return content.strip()


def check_chat():
    # Probe chat independently of retrieval instructions and citation formatting.
    answer = chat([{"role": "user", "content": "What is 2 + 3? Reply only with the digit."}])
    if answer not in ("5", "5."):
        raise OperationError("Chat responded but failed the arithmetic check. Expected a single 5")


def generate(prompt, *, system, schema, warm=False, stats=None, model=None):
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 24000:
        raise OperationError("Use a nonempty prompt within 24000 bytes")
    return chat([{"role": "system", "content": system},
                 {"role": "user", "content": prompt}], schema=schema, warm=warm, stats=stats, model=model)
