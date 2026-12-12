"""Try a release handoff with two members and two imported channels on loopback."""

import argparse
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


def run(store, url, *, discover=False, interactive=False, semantic=False, changes=False):
    editor = Bridge(url, "demo", store.member("demo", "alice", "admin"))
    newcomer = Bridge(url, "demo", store.member("demo", "bob", "member"))
    editor.post("rooms", {"room_id": "launch"})
    editor.post("rooms/launch/members", {"principal": "bob", "role": "member"})
    topic = {"room_id": "launch", "key": "gateway-release"}

    def import_turns(session, turns):
        body = {"source_metadata_version": 1, "user_id": "launch", "session_id": session,
                "request_id": session, "messages": [{"role": "user", "speaker": speaker, "content": content}
                                                    for speaker, content in turns]}
        req = Request(url + "/add", data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + editor.token})
        with build_opener(ProxyHandler({})).open(req, timeout=10) as response:
            response.read()

    def import_chat(session, speaker, content):
        import_turns(session, [(speaker, content)])
        view = tool(newcomer, "memory_state", room_id="launch", speaker=speaker, session_id=session)
        return view["states"][0]["current"]

    def propose(record, operation, **options):
        return tool(editor, "memory_handoff_propose", **topic, record=record, source="示例发布会纪要",
                    operation_id=operation, allow_declared=True, **options)["revision_id"]

    if changes:
        room = {"room_id": "launch"}
        plan = {**room, "key": "gateway"}
        turns = [("小李", "【gateway】我们决定网关周四上午十点发布。"), ("小金", "客服周四需要安排培训。"),
                 ("小陈", "【gateway】我反对网关周四上午十点发布，回归测试周四还没有完成。"),
                 ("小刘", "周报发群里了。"), ("小林", "【gateway】团队最终决定网关从周四上午十点改到周五下午三点发布。因为回归测试周五上午才能完成。")]
        for speaker, message in turns:
            print(f"  {speaker}  {message}")
        import_turns("release", turns)
        first = next(d for d in editor.post("handoffs/drafts/list", room)["items"]
                     if d["sources"][0]["quote"] == turns[0][1])
        editor.post("handoffs/drafts/" + first["draft_id"] + "/confirm", room)
        original = tool(newcomer, "memory_handoff", **plan)["current"]
        print("原计划已在模拟房间中确认   ", original["decision"])
        scan = editor.post("handoffs/changes", room, timeout=195)
        print(f"模型比较了 {scan['evaluated']} 条候选消息，留下 {scan['drafted']} 条变更线索。")
        rows = editor.post("handoffs/drafts/list", room)["items"]
        assert not newcomer.post("handoffs/drafts/list", room)["items"]
        assert tool(newcomer, "memory_handoff", **plan)["current"] == original
        for row in reversed(rows):
            if row.get("change_status"):
                print("仅供核对" if row["review_only"] else "可供确认", row["sources"][0]["speaker"], row["record"])
        candidate = next((d for d in rows if d.get("change_status") == "adopted" and not d["review_only"]), None)
        if not candidate or not interactive:
            print("保留原计划。只有关联到已确认版本的明确变更才能提交确认。")
            return
        print("将替换   ", candidate["previous"])
        for evidence in [candidate["sources"][1], *candidate["objections"], candidate["sources"][0]]:
            print("关联原话   ", evidence["speaker"], evidence["quote"])
        if input("输入 y 确认并共享上述变更及关联原话，回车保留原计划  ").strip().lower() != "y":
            return
        editor.post("handoffs/drafts/" + candidate["draft_id"] + "/confirm", room)
        latest = tool(newcomer, "memory_handoff", **plan)
        print("接手人现在看到   ", latest["current"]["decision"])
        for objection in latest["current"]["transition"]["objections"]:
            print("曾经提出异议   ", objection["speaker"], objection["statement"])
        ref = latest["support"][0]["evidence_id"]
        editor.post(f"evidence/{ref}/withdraw", {})
        assert tool(newcomer, "memory_handoff", **plan)["current"] is None
        print("撤回新决定原话后，当前无有效决定。")
        return

    first = propose("决定：网关周四发布\n公布人：发布组", "plan")
    assert tool(newcomer, "memory_handoff", **topic)["current"] is None
    editor.post(f"memories/{first}/confirm", {})
    plan = tool(newcomer, "memory_handoff", **topic)["current"]
    assert plan["responsibility"]["status"] == "unresolved"
    print(f"原计划  {plan['decision']}。{plan['responsibility']['announcer']}负责公布，执行负责人尚未明确。")

    if semantic:
        turns = [("小李", "要不把网关发布改到周六？还需要负责人批准。"),
                 ("小林", "【gateway-release】网关发布时间已从周四改到周五下午，由小梅负责。")]
        for speaker, message in turns:
            print(f"  {speaker}  {message}")
        import_turns("release", turns)
        room = {"room_id": topic["room_id"]}
        result = editor.post("handoffs/discover", room, timeout=195)
        print(f"模型检查了 {result['evaluated']} 条候选发言，生成 {result['drafted']} 份草稿。")
        assert not newcomer.post("handoffs/drafts/list", room)["items"]
        assert tool(newcomer, "memory_handoff", **topic)["current"] == plan
        print("确认前，接手人仍然看到周四的计划。")
        for draft in editor.post("handoffs/drafts/list", room)["items"]:
            print("原话   ", draft["sources"][0]["quote"])
            print(draft["record"])
            if not interactive or draft["key"] != topic["key"]:
                continue
            if input("确认替换演示房间中的原计划？输入 y 确认，回车跳过  ").strip().lower() != "y":
                continue
            editor.post(f"handoffs/drafts/{draft['draft_id']}/confirm", room)
            latest = tool(newcomer, "memory_handoff", **topic)
            print("接手人现在看到   ", latest["current"]["decision"])
            ref = latest["support"][0]["evidence_id"]
            editor.post(f"evidence/{ref}/withdraw", {})
            assert tool(newcomer, "memory_handoff", **topic)["current"] is None
            print("撤回原话后，当前无有效决定。")
            break
        return
    if discover:
        turns = [("小李", "建议推迟到周六，大家觉得呢？"),
                 ("小林", "【gateway-release】我们决定网关周五下午发布。"),
                 ("小陈", "因为回归测试周五上午才能完成。"), ("小梅", "由小梅负责，小陈复核，小周备份。")]
        print("\n发布群讨论（模拟）")
        for speaker, message in turns:
            print(f"  {speaker}  {message}")
        import_turns("release", turns)
        room = {"room_id": topic["room_id"]}
        draft, = editor.post("handoffs/drafts/list", room)["items"]
        assert not newcomer.post("handoffs/drafts/list", room)["items"]
        assert tool(newcomer, "memory_handoff", **topic)["current"] == plan
        print("\n自动发现  1 条待确认草稿，引用了", len(draft["sources"]), "条原话。")
        print("房间      launch    主题    " + draft["key"])
        print(draft["record"])
        print("\n此时接手人仍然看到原计划。")
        if interactive:
            accept = input("把这份交接共享到演示房间？输入 y 确认，按回车忽略  ").lower().strip() == "y"
        else:
            print("演示程序模拟成员点击「确认并共享」。")
            accept = True
        action = "confirm" if accept else "dismiss"
        editor.post(f"handoffs/drafts/{draft['draft_id']}/{action}", room)
        if not accept:
            assert tool(newcomer, "memory_handoff", **topic)["current"] == plan
            print("已忽略草稿。当前决定仍为周四发布。")
            return
    else:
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
    assert handoff["history"][0]["revision_id"] == first and len(handoff["support"]) == (3 if discover else 2)
    print(f"新同事  {current['decision']}，原因是{current['reason']}。")
    print(f"分工    {roles['owner']}负责，{roles['reviewer']}复核，{roles['backup']}备份。")
    for source in sorted(handoff["support"], key=lambda row: row["session_id"]):
        print(f"依据    #{source['session_id']} · {source['speaker']}（{source['recorded_by']} 导入）  "
              f"{source['statement']}")
    past = tool(newcomer, "memory_handoff", **topic, at_seq=plan["valid_from_seq"])
    assert past["current"] == plan
    print(f"回看    {past['current']['decision']}。")
    qa_ref = next(row["evidence_id"] for row in handoff["support"] if row["speaker"] == "小陈")
    editor.post(f"evidence/{qa_ref}/withdraw", {})
    after = tool(newcomer, "memory_handoff", **topic)
    if after["current"] is not None:
        raise RuntimeError("Decision still available after evidence withdrawal")
    print("撤回    测试依据已撤回，当前无有效决定，旧计划也没有自动恢复。")


def lesson_demo(store, url, interactive):
    alice = Bridge(url, "demo", store.member("demo", "alice", "admin"))
    bob = Bridge(url, "demo", store.member("demo", "bob", "member"))
    room = {"room_id": "backend"}
    alice.post("rooms", room)
    alice.post("rooms/backend/members", {"principal": "bob", "role": "member"})

    def lookup():
        return bob.post("contexts", {**room, "query": "网关缓存", "shared_only": True})["items"]

    print("本机演示 · 用模拟的 DSH 修复摘要，实际调用团队服务。退出后清除演示数据。")
    report = "问题：网关缓存重复命中\n修复：查询前去掉键两端的空格\n验证：回归测试通过"
    body = {**room, "record": report, "runner": "node"}
    shared = alice.post("lessons/capture", body)
    if shared["state"] != "shared" or lookup()[0]["revision_id"] != shared["revision_id"]:
        raise RuntimeError("Expected a shared fix")
    print("\nAlice 修复了一个问题。Bob 在同一房间查到\n" + lookup()[0]["assertion"])
    alternative = report.replace("查询前", "写入前")
    draft = alice.post("lessons/capture", dict(body, record=alternative))
    if draft.get("reason") != "conflict" or bob.post("handoffs/drafts/list", room)["items"]:
        raise RuntimeError("Expected a private conflict")
    print("\nAlice 又提交了另一种修法。只有她能看到待确认的版本。")
    print("原方案　", lookup()[0]["assertion"].splitlines()[1])
    print("新方案　", alternative.splitlines()[1])
    accept = interactive and input("以 Alice 的身份替换原方案吗？输入 y 确认，回车保留原方案　").strip().lower() == "y"
    action = "confirm" if accept else "dismiss"
    alice.post(f"handoffs/drafts/{draft['draft_id']}/{action}", room)
    current = lookup()[0]
    print("\nBob 现在看到的方案　", current["assertion"].splitlines()[1])
    receipt = alice.post(f"memories/{current['revision_id']}/withdraw", {})
    if lookup() or alice.post("lessons/capture", body)["state"] != "withdrawn":
        raise RuntimeError("A withdrawn fix returned")
    print("Alice 撤回后，Bob 已查不到这条经验。重复上报也没有恢复旧记录。")
    print("演示撤回回执　", receipt["receipt_id"])


def guard_demo(store, url, interactive):
    alice = Bridge(url, "demo", store.member("demo", "alice", "admin"))
    bob = Bridge(url, "demo", store.member("demo", "bob", "member"))
    room = {"room_id": "backend"}
    alice.post("rooms", room)
    alice.post("rooms/backend/members", {"principal": "bob", "role": "member"})
    task = "帮我给订单服务接入 Redis 缓存"

    def propose(statement):
        draft = alice.post("handoffs/capture", dict(room, natural=True, text=statement))
        return "handoffs/drafts/" + draft["draft_id"] + "/confirm"

    def check():
        return bob.post("handoffs/check", dict(room, task=task))["conflict"]

    print("本地双人演示 · 调用真实团队服务，模拟用户对话，不会修改代码。")
    alice.post(propose("缓存统一用 Redis。"), room)
    print("\nAlice 已确认团队使用 Redis。")
    change = propose("缓存统一改用 Caffeine，因为降低运维成本。")
    draft, = alice.post("handoffs/drafts/list", room)["items"]
    print("Alice 提出变更，当前版本仍然有效。")
    print(draft["previous"], "\n↓\n" + draft["record"])
    if check():
        raise RuntimeError("A private draft affected a teammate's task")
    if interactive:
        input("\n按回车模拟 Alice 确认变更　")
    alice.post(change, room)
    conflict = check()
    if not conflict or conflict["current"] != "Caffeine":
        raise RuntimeError("Expected a confirmed decision conflict")
    print("\nBob 的任务　", task)
    print("执行前提醒　", conflict["decision"], " · ", conflict["reason"])
    print("1　遵循团队方案\n2　仅本次按原要求\n3　暂停任务")
    choice = input("以 Bob 的身份选择，回车默认暂停　").strip() if interactive else "1"
    if choice not in ("1", "2") or check() != conflict:
        print("任务已暂停。")
    else:
        revised = task.replace(conflict["requested"], conflict["current"]) if choice == "1" else task
        print("将交给开发助手的任务　", revised)
    view = bob.post("handoffs/read", dict(room, key=conflict["key"]))
    print("当前团队决定　", view["current"]["decision"])
    print("上一版　", view["history"][0]["decision"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--discover", action="store_true", help="Generate a draft from a group conversation")
    parser.add_argument("--interactive", action="store_true", help="Accept or dismiss the generated draft yourself")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--guard", action="store_true", help="Try decision updates and a conflicting task before execution")
    mode.add_argument("--lessons", action="store_true", help="Try automatic fix sharing, conflict review and withdrawal")
    mode.add_argument("--semantic", action="store_true", help="Use the configured decision model on two demo messages (paid)")
    mode.add_argument("--changes", action="store_true", help="Trace a disagreement and a revised plan in demo messages (paid)")
    opts = parser.parse_args()
    options = {}
    if opts.semantic or opts.changes:
        from .decision_semantics import DecisionModel

        model = DecisionModel.from_environment()
        if not model:
            parser.error("Semantic demos require TEAM_DECISION_MODEL_KEY")
        options = {"decision_room": "launch", "decision_model": model}
    with TemporaryDirectory() as root, closing(Store(Path(root) / "team")) as store:
        with ThreadingHTTPServer(("127.0.0.1", 0), handler(store, compat_workspace="demo", **options)) as server:
            thread = Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                if opts.guard:
                    return guard_demo(store, f"http://127.0.0.1:{server.server_port}", opts.interactive)
                if opts.lessons:
                    return lesson_demo(store, f"http://127.0.0.1:{server.server_port}", opts.interactive)
                run(store, f"http://127.0.0.1:{server.server_port}", discover=opts.discover or opts.interactive,
                    interactive=opts.interactive, semantic=opts.semantic, changes=opts.changes)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
