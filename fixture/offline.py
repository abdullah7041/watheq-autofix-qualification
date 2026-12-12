"""No network routes out of this fixture. No API credential or real input."""
import io
import json
from email.message import Message
from unittest.mock import patch

import gateway


def event(name, **fields):
    return ("data: " + json.dumps(dict(type=name, **fields)) + "\n\n").encode()


class Service:
    calls = 0

    def __init__(self, *args, **kwargs):
        pass

    def request(self, method, path, body, headers):
        request = json.loads(body)
        assert method == "POST" and path == "/api/v1/responses"
        assert request["model"] == gateway.MODEL and request["reasoning"]["effort"] == "medium"
        assert request["max_output_tokens"] == gateway.MAX_OUTPUT
        assert headers["Authorization"] == "Bearer synthetic"
        names = {t["name"] for t in request["tools"]}
        assert names.issubset({"exec_command", "write_stdin", "exec", "wait"})
        assert not any(i["type"] == "additional_tools" for i in request["input"])
        self.custom = "exec" in names
        Service.calls += 1
        if Service.calls == 2:
            outputs = [i["output"] for i in request["input"] if i["type"].endswith("call_output")]
            print("tool result verified", "offline-ok" in str(outputs))
            assert "offline-ok" in str(outputs)
        assert Service.calls <= 2

    def getresponse(self):
        item = dict(id="msg_test", type="message", role="assistant", status="completed",
                    content=[dict(type="output_text", text="fixture success", annotations=[])])
        if Service.calls == 1:
            item = dict(id="fc_test", call_id="call_fixture", status="completed")
            if self.custom:
                item.update(type="custom_tool_call", name="exec", input='text("offline-ok")')
            else:
                item.update(type="function_call", name="exec_command", arguments=json.dumps({"cmd": "echo offline-ok"}))
        usage = dict(cost=0.001, input_tokens=8, output_tokens=2, total_tokens=10)
        response = io.BytesIO(event("response.created", response=dict(id="resp_test", status="in_progress")) +
                              event("response.output_item.done", output_index=0, item=item) +
                              event("response.completed", response=dict(id="resp_test", status="completed",
                                                                         output=[item], usage=usage)))
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "text/event-stream"
        return response

    def close(self):
        pass


original = gateway.clean_request


def contract(data):
    for tool in data.get("tools", []):
        print("tool descriptor", tool["type"], tool.get("name"), [(t["type"], t.get("name")) for t in tool.get("tools", [])])
    print("request bytes", len(json.dumps(data).encode()), "fields", sorted(data.keys()))
    for item in data["input"]:
        if item.get("type") != "additional_tools":
            continue
        print("additional tools fields", sorted(item.keys()))
        for key, value in item.items():
            if isinstance(value, list):
                for group in value:
                    print("nested", group.get("name"), [(t.get("type"), t.get("name")) for t in group.get("tools", [])])
                print(key, len(value), [(t.get("type"), t.get("name"), sorted(t.keys())) if isinstance(t, dict)
                                        else type(t).__name__ for t in value[:12]])
            elif isinstance(value, dict):
                print(key, sorted(value.keys())[:10])
            else:
                print(key, type(value).__name__)
    print("client", data.get("model"), "stream", data.get("stream"),
          "tool types", sorted({t["type"] for t in data.get("tools", [])}),
          "input types", sorted({i.get("type", "message") for i in data["input"]}))
    try:
        return original(data)
    except ValueError as err:
        print("rejected:", str(err)[:65])
        raise


catalogue = dict(data=[dict(id=gateway.MODEL, pricing=dict(prompt="0.000002", completion="0.00001"))])
with patch.object(gateway, "clean_request", contract), patch.object(gateway.http.client, "HTTPSConnection", Service), \
        patch.object(gateway, "urlopen", side_effect=lambda *a, **k: io.BytesIO(json.dumps(catalogue).encode())):
    with gateway.HTTPServer(("0.0.0.0", 8080), gateway.Gateway) as server:
        server.ledger = gateway.Ledger()
        server.serve_forever()
