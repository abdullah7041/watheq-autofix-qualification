"""One serial Responses API gateway per investigation. No client-supplied routing."""
import http.client
import json
import os
import sys
from urllib.request import urlopen
from decimal import Decimal, ROUND_CEILING
from http.server import BaseHTTPRequestHandler, HTTPServer

MODEL = "openai/gpt-6.2-sol"
CAP = 500_000  # microdollars
MAX_CALLS = 12
MAX_BYTES = 110_000
MAX_OUTPUT = 4096


def check_rates(models):
    [rates] = [model["pricing"] for model in models if model["id"] == MODEL]
    ceilings = {"prompt": "0.000002", "completion": "0.00001", "input_cache_write": "0.000003",
                "input_cache_read": "0.000002", "request": "0", "internal_reasoning": "0"}
    for field, maximum in ceilings.items():
        value = rates[field] if field in ("prompt", "completion") else rates.get(field, "0")
        if not 0 <= Decimal(value) <= Decimal(maximum):
            raise ValueError("Unknown or excessive model rate")
    if any(int(tier.get("min_prompt_tokens", 0)) <= MAX_BYTES + 8192 for tier in rates.get("overrides", [])):
        raise ValueError("Variable pricing within the request limit")


def local_tools(items):
    # Codex 0.172 places local descriptors in an additional_tools input item.
    # Send only local execution tools to the Responses API. Never forward
    # hosted tools, delegation, remote servers, or the opaque descriptor item.
    functions = {}
    for item in items:
        if item.get("type") != "additional_tools":
            continue
        if not isinstance(item.get("tools"), list):
            raise ValueError("Invalid tool definitions")
        for group in item["tools"]:
            if group.get("type") != "namespace" or not isinstance(group.get("tools"), list):
                raise ValueError("Only local tool namespaces permitted")
            if group.get("name") != "functions":
                continue
            for tool in group["tools"]:
                name = tool.get("name")
                if name == "exec" and tool["type"] == "custom":
                    functions[name] = {key: tool[key] for key in ("name", "type", "description", "format") if key in tool}
                    continue
                if name not in ("exec_command", "write_stdin", "wait"):
                    continue
                if tool["type"] != "function" or not isinstance(tool.get("parameters"), dict):
                    raise ValueError("Invalid local function")
                functions[name] = {key: tool[key] for key in ("name", "type", "parameters", "description") if key in tool}
    if not {"exec", "exec_command"}.intersection(functions):
        raise ValueError("No local execution tool")
    return list(functions.values())


def clean_request(data):
    if data.get("model") != MODEL or data.get("stream") is not True:
        raise ValueError("Unexpected model or mode")
    tools = data.get("tools", [])
    if not isinstance(tools, list) or any(tool["type"] not in ("function", "custom") for tool in tools):
        raise ValueError("Only local tools permitted")
    items = data["input"]
    if not isinstance(items, list) or not items or len(items) > 128:
        raise ValueError("Invalid input")
    if any(item.get("type") == "additional_tools" for item in items):
        tools = local_tools(items)
        items = [item for item in items if item.get("type") != "additional_tools"]
        if not items:
            raise ValueError("Missing conversation")
    for item in items:
        if item.get("type", "message") not in ("message", "function_call", "function_call_output",
                                                "custom_tool_call", "custom_tool_call_output", "reasoning"):
            raise ValueError("Unbounded input type")
        for field in ("content", "output"):
            parts = item.get(field, "")
            if not isinstance(parts, str) and (not isinstance(parts, list) or any(
                    part["type"] not in ("input_text", "output_text") for part in parts)):
                raise ValueError("Only text inputs permitted")
    allowed = ("model", "instructions", "input", "tools", "stream", "parallel_tool_calls")
    safe = {key: data[key] for key in allowed if key in data}
    safe.update(tools=tools, input=items)
    safe.update(store=False, reasoning={"effort": "medium"}, max_output_tokens=MAX_OUTPUT,
                provider={"only": ["OpenAI"], "allow_fallbacks": False, "require_parameters": True,
                          "max_price": {"prompt": 2, "completion": 10, "request": 0}})
    return json.dumps(safe, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


class Ledger:
    def __init__(self):
        self.remaining = CAP
        self.calls = 0
        self.confirmed = 0
        self.closed = False

    def seal(self):
        self.closed = True
        if not self.calls or self.calls != self.confirmed:
            raise ValueError("Incomplete usage")
        return "requests=%d remaining_microdollars=%d" % (self.calls, self.remaining)

    def reserve(self, body):
        # Text only. Bound tokens by serialized UTF-8 bytes plus framing and cache-write margin.
        reserve = (len(body) + 8192) * 3 + MAX_OUTPUT * 10
        if self.closed or self.calls != self.confirmed or len(body) > MAX_BYTES or reserve > self.remaining or self.calls >= MAX_CALLS:
            raise ValueError("Investigation limit")
        self.calls += 1
        self.remaining -= reserve
        return reserve

    def reconcile(self, reserve, usage):
        if self.closed or self.calls != self.confirmed + 1 or not isinstance(usage, dict) or usage.get("cost") is None:
            raise ValueError("Missing usage or reservation")
        cost = Decimal(str(usage["cost"]))
        if not cost.is_finite() or cost <= 0:
            raise ValueError("Unconfirmed cost")
        actual = int((cost * 1_000_000).to_integral_value(rounding=ROUND_CEILING))
        if actual > reserve:
            raise ValueError("Reservation exceeded")
        self.remaining += reserve - actual
        self.confirmed += 1


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_error(404)

    def do_POST(self):
        # HTTPServer is serial. Only the host via docker exec can request a
        # receipt, and it queues behind the last stream including its EOF.
        if self.path == "/seal" and self.client_address[0] == "127.0.0.1":
            try:
                receipt = self.server.ledger.seal().encode()
            except ValueError:
                return self.send_error(409)
            self.send_response(200)
            self.send_header("Content-Length", str(len(receipt)))
            self.end_headers()
            return self.wfile.write(receipt)
        if self.path != "/api/v1/responses":
            print("gateway=unsupported_route", flush=True)
            return self.send_error(404)
        stage = "invalid_frame"
        try:
            size = int(self.headers["Content-Length"])
            if not 0 < size <= MAX_BYTES or self.headers.get("Transfer-Encoding"):
                raise ValueError()
            stage = "unsupported_request"
            body = clean_request(json.loads(self.rfile.read(size)))
            stage = "reservation_refused"
            reserve = self.server.ledger.reserve(body)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            print("gateway=" + stage, flush=True)
            return self.send_error(400, "Unsupported request or budget reached")
        upstream = http.client.HTTPSConnection("openrouter.ai", timeout=150)
        try:
            stage = "pricing_unconfirmed"
            with urlopen("https://openrouter.ai/api/v1/models", timeout=10) as catalogue:
                check_rates(json.load(catalogue)["data"])
            stage = "provider_unreachable"
            upstream.request("POST", self.path, body, {
                "Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"],
                "Content-Type": "application/json", "Accept": "text/event-stream"})
            response = upstream.getresponse()
            if response.status != 200 or response.headers.get_content_type() != "text/event-stream":
                print("gateway=provider_response_" + str(response.status), flush=True)
                self.server.ledger.remaining = 0
                return self.send_error(502, "Provider unavailable")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            stage = "stream_incomplete"
            usage = None
            for line in response:
                if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                    event = json.loads(line[5:])
                    if event.get("type") == "response.completed":
                        usage = event["response"]["usage"]
                self.wfile.write(line)
            stage = "usage_unconfirmed"
            self.server.ledger.reconcile(reserve, usage)
        except Exception:
            print("gateway=" + stage, flush=True)
            # A failed connection may still have been billed. Never release the reservation.
            self.server.ledger.remaining = 0
        finally:
            upstream.close()
            print("requests=%d remaining_microdollars=%d" % (
                self.server.ledger.calls, self.server.ledger.remaining), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--seal"]:
        client = http.client.HTTPConnection("127.0.0.1", 8080, timeout=15)
        client.request("POST", "/seal", b"")
        response = client.getresponse()
        if response.status != 200:
            sys.exit(1)
        print(response.read().decode("ascii"))
        sys.exit(0)
    with HTTPServer(("0.0.0.0", 8080), Gateway) as server:
        server.ledger = Ledger()
        server.serve_forever()
