"""Forward bounded Responses API requests for a read-only benchmark harness."""

from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


UPSTREAM = "https://dashscope.aliyuncs.com/compatible-mode/v1/responses"
MODEL = "deepseek-v4-flash-0731"
OUTPUT_LIMIT = 8192
REQUEST_LIMIT = 160_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def usage_from(body, stream):
    if stream:
        events = (json.loads(line[5:]) for line in body.decode().splitlines()
                  if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]"))
        usages = [event.get("response", {}).get("usage") for event in events
                  if event.get("type") in ("response.completed", "response.incomplete", "response.failed")]
        usage = next((row for row in reversed(usages) if row), None)
    else:
        usage = json.loads(body).get("usage")
    if not usage:
        return None
    return {"prompt_tokens": usage["input_tokens"], "completion_tokens": usage["output_tokens"],
            "prompt_tokens_details": usage.get("input_tokens_details") or {}}


def function_tools(tools, allowed):
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "namespace":
            namespace = tool.get("name")
            for member in tool.get("tools", []):
                if isinstance(member, dict) and member.get("type") == "function":
                    name = f"{namespace}__{member.get('name')}"
                    if name in allowed:
                        yield {key: member[key] for key in ("type", "description", "parameters", "strict") if key in member} | {"name": name}
        elif tool.get("type") == "function" and tool.get("name") in allowed:
            yield {key: tool[key] for key in ("type", "name", "description", "parameters", "strict") if key in tool}


def flatten_call(item):
    if not isinstance(item, dict) or item.get("type") not in ("function_call", "function_call_output"):
        return item
    call = {key: value for key, value in item.items() if key != "namespace"}
    if item.get("namespace") and item.get("name"):
        call["name"] = f"{item['namespace']}__{item['name']}"
    return call


def restore_namespace(body, stream, allowed):
    mapped = {name: name.rsplit("__", 1) for name in allowed if name.startswith("mcp__archive__")}
    if not mapped:
        return body

    def restore(item):
        if isinstance(item, dict) and item.get("type") == "function_call" and item.get("name") in mapped:
            item["namespace"], item["name"] = mapped[item["name"]]

    def rewrite(event):
        restore(event.get("item"))
        for item in event.get("response", event).get("output", []):
            restore(item)
        return json.dumps(event, ensure_ascii=False)

    if not stream:
        return rewrite(json.loads(body)).encode()
    lines = ["data: " + rewrite(json.loads(line[5:]))
             if line.startswith("data:") and line[5:].strip() not in ("", "[DONE]") else line
             for line in body.decode().splitlines()]
    return ("\n".join(lines) + "\n").encode()


def bounded_request(payload, allowed_tools, *, permit_tools=True):
    """Pass only local function definitions and enforce the frozen model and token cap."""
    if not isinstance(payload, dict) or payload.get("model") != MODEL or payload.get("previous_response_id"):
        raise ValueError("Use the pinned model with full, stateless input")
    allowed = list(function_tools(payload.get("tools", []), allowed_tools))
    updated = {**payload, "tools": allowed if permit_tools else [], "store": False, "background": False}
    if isinstance(payload.get("input"), list):
        updated["input"] = [flatten_call(item) for item in payload["input"]]
        if not permit_tools:
            updated["input"].append({"role": "user", "content": "Return the final answer in the specified JSON format using original messages you have opened."})
    if not permit_tools or not allowed or not isinstance(updated.get("tool_choice", "auto"), str):
        updated["tool_choice"] = "auto" if permit_tools and allowed else "none"
    limit = payload.get("max_output_tokens", OUTPUT_LIMIT)
    if type(limit) is not int or limit <= 0:
        raise ValueError("Invalid model output limit")
    updated["max_output_tokens"] = min(limit, OUTPUT_LIMIT)
    return updated


@dataclass
class Route:
    case: str
    arm: str
    tools: frozenset[str]
    turns: int
    seen: int = 0
    lock: Lock = field(default_factory=Lock)
    requests: list = field(default_factory=list)

    def take_turn(self):
        with self.lock:
            if self.seen >= self.turns:
                raise ValueError("Benchmark model-turn budget exhausted")
            self.seen += 1
            return self.seen, self.seen < self.turns


class Relay(ThreadingHTTPServer):
    def __init__(self, meter, api_key, budget_error):
        super().__init__(("127.0.0.1", 0), Handler)
        self.meter = meter
        self.api_key = api_key
        self.budget_error = budget_error
        self.routes = {}
        self.client = build_opener(NoRedirect())

    def request(self, route, raw):
        parsed = json.loads(raw)
        step, tools = route.take_turn()
        payload = bounded_request(parsed, route.tools, permit_tools=tools)
        route.requests.append({"available": [(tool.get("type"), tool.get("name")) for tool in parsed.get("tools", [])
                                            if isinstance(tool, dict)],
                               "forwarded": [tool["name"] for tool in payload["tools"]]})
        request_body = json.dumps(payload, ensure_ascii=False).encode()
        request, ceiling = self.meter.reserve([{"content": request_body.decode()}], payload["max_output_tokens"],
                                              route.case, f"{route.arm}_{step}")
        status, usage, uncertain = "transport_error", None, True
        try:
            packet = Request(UPSTREAM, data=request_body, method="POST", headers={
                "Authorization": "Bearer " + self.api_key, "Content-Type": "application/json",
            })
            with self.client.open(packet, timeout=120) as response:
                status = response.status
                body = response.read(8_000_001)
                if len(body) > 8_000_000:
                    raise ValueError("Upstream response exceeds the benchmark byte cap")
                content = response.headers.get("Content-Type", "application/json")
                is_stream = "text/event-stream" in content
                usage = usage_from(body, is_stream)
                if usage is None:
                    raise ValueError("Upstream response has no terminal usage")
                uncertain = False
                return status, content, restore_namespace(body, is_stream, route.tools)
        except HTTPError as failure:
            status = failure.code
            uncertain = status >= 500
            return status, "application/json", failure.read(64_000)
        finally:
            self.meter.settle(request, ceiling, usage, status=status, ambiguous=uncertain)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, status, content, data):
        self.send_response(status)
        self.send_header("Content-Type", content)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # A successful discovery response would replace the client's model catalog.
        self.send(404, "application/json", b'{"error":{"message":"Unknown benchmark route"}}')

    def do_POST(self):
        route, separator, resource = self.path.removeprefix("/").partition("/")
        if not separator or resource != "v1/responses" or route not in self.server.routes:
            self.send(404, "application/json", b'{"error":{"message":"Unknown benchmark route"}}')
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= REQUEST_LIMIT:
                raise ValueError("Invalid request length")
            status, content, body = self.server.request(self.server.routes[route], self.rfile.read(size))
        except self.server.budget_error:
            self.send(402, "application/json", b'{"error":{"message":"Benchmark budget exhausted"}}')
        except (ValueError, KeyError, TypeError, URLError, TimeoutError):
            self.send(422, "application/json", b'{"error":{"message":"Invalid or incomplete benchmark request"}}')
        else:
            self.send(status, content, body)
