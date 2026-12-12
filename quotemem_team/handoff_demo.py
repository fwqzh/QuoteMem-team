"""Try a release handoff with two members and two imported channels on loopback."""

from contextlib import closing
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.request import ProxyHandler, Request, build_opener

from .__main__ import handler
from .mcp import Bridge
from .store import Store


def tool(client, name, **arguments):
    result = client.call({"name": name, "arguments": arguments})
    if result["isError"]:
        raise RuntimeError(result["structuredContent"])
    return result["structuredContent"]


def run(store, url):
    editor = Bridge(url, "demo", store.member("demo", "alice", "admin"))
    newcomer = Bridge(url, "demo", store.member("demo", "bob", "member"))
    editor.post("rooms", {"room_id": "launch"})
    editor.post("rooms/launch/members", {"principal": "bob", "role": "member"})
    topic = {"room_id": "launch", "key": "gateway-release"}

    def import_chat(session, speaker, content):
        body = {"source_metadata_version": 1, "user_id": "launch", "session_id": session,
                "request_id": session, "messages": [{"role": "user", "speaker": speaker, "content": content}]}
        req = Request(url + "/add", data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + editor.token})
        with build_opener(ProxyHandler({})).open(req, timeout=10) as response:
            response.read()
        view = tool(newcomer, "memory_state", room_id="launch", speaker=speaker, session_id=session)
        return view["states"][0]["current"]

    def propose(record, operation, **options):
        return tool(editor, "memory_handoff_propose", **topic, record=record, source="示例发布会纪要",
                    operation_id=operation, allow_declared=True, **options)["revision_id"]

    first = propose("决定：网关周四发布\n公布人：发布组", "plan")
    assert tool(newcomer, "memory_handoff", **topic)["current"] is None
    editor.post(f"memories/{first}/confirm", {})
    plan = tool(newcomer, "memory_handoff", **topic)["current"]
    assert plan["responsibility"]["status"] == "unresolved"
    print(f"原计划  {plan['decision']}。{plan['responsibility']['announcer']}负责公布，执行负责人尚未明确。")

    dev = import_chat("engineering", "小李", "网关构建已经完成。")
    qa = import_chat("qa", "小陈", "回归测试周五上午才能完成。")
    revision = propose("决定：网关周五下午发布\n原因：等待回归测试完成\n负责人：小梅\n复核人：小陈\n备份：小周",
                       "reschedule", expected_revision_id=first, depends_on=[dev["revision_id"], qa["revision_id"]])
    assert tool(newcomer, "memory_handoff", **topic)["current"] == plan
    editor.post(f"memories/{revision}/confirm", {})
    latest = tool(newcomer, "memory_handoff", room_id="launch")["recent"][0]
    handoff = tool(newcomer, "memory_handoff", room_id="launch", key=latest["key"])
    current = handoff["current"]
    roles = current["responsibility"]
    assert handoff["history"][0]["revision_id"] == first and len(handoff["support"]) == 2
    print(f"新同事  {current['decision']}，原因是{current['reason']}。")
    print(f"分工    {roles['owner']}负责，{roles['reviewer']}复核，{roles['backup']}备份。")
    for source in sorted(handoff["support"], key=lambda row: row["session_id"]):
        print(f"依据    #{source['session_id']} · {source['speaker']}（{source['recorded_by']} 导入）  "
              f"{source['statement']}")
    past = tool(newcomer, "memory_handoff", **topic, at_seq=plan["valid_from_seq"])
    assert past["current"] == plan
    print(f"回看    {past['current']['decision']}。")
    editor.post(f"evidence/{qa['evidence']['id']}/withdraw", {})
    after = tool(newcomer, "memory_handoff", **topic)
    if after["current"] is not None:
        raise RuntimeError("Decision still available after evidence withdrawal")
    print("撤回    测试依据已撤回，当前无有效决定，旧计划也没有自动恢复。")


def main():
    with TemporaryDirectory() as root, closing(Store(Path(root) / "team")) as store:
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(store, compat_workspace="demo")) as server:
            thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                run(store, f"http://127.0.0.1:{server.server_port}")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
