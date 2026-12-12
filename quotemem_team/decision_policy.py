"""Conservative, room-local decision topics and pre-task conflict checks.

Never compare a task to private drafts, search hits, or historical text. An
explicit topic wins over an inferred one. Only a single positive technology
choice can change a task, and only after the user selects it in the host.
"""
from dataclasses import dataclass
import re

from . import decision_cues, handoff, room_history, rooms
from .auto_lessons import PRIVATE
from .store import text


# Closed vocabulary for substitutions. Do not put arbitrary memory content
# into a task. An ambiguous Redis role needs an explicit cache/queue cue.
OPTIONS = {
    "cache": ("Redis", "Caffeine", "Memcached", "Valkey"),
    "database": ("PostgreSQL", "MySQL", "SQLite", "MariaDB", "MongoDB"),
    "queue": ("Kafka", "RabbitMQ", "Pulsar", "RocketMQ"),
    "api": ("REST", "GraphQL", "gRPC"),
    "architecture": ("单体", "微服务", "monolith", "microservices"),
}
TOPICS = {"cache": ("cache", "缓存"), "database": ("database", "db", "数据库"),
          "queue": ("queue", "消息队列"), "api": ("api", "接口协议"),
          "architecture": ("architecture", "架构")}
ALIASES = {"postgres": "PostgreSQL", "postgresql": "PostgreSQL", "restful": "REST"}
for names in OPTIONS.values():
    ALIASES.update({name.casefold(): name for name in names})
TECH = re.compile(r"(?<![a-z0-9_.-])(?:" + "|".join(sorted(ALIASES, key=len, reverse=True)) +
                  r")(?![a-z0-9_.-])", re.I)
TAG = re.compile(r"^(?:\[([\w .-]{1,80})\]|【([\w .-]{1,80})】)\s*")
PREFIX = re.compile(r"^(?:(?:我们|团队|大家)?(?:最终|已经|一致|正式)?决定了?|拍板了?|最终确定|"
                    r"(?:final )?decision\s*[:：]|(?:we|the team) (?:have )?(?:decided|agreed)(?: to)?)\s*[:：,，]?\s*", re.I)
SCOPE = re.compile(r"([\w.-]{1,26}?(?:服务|模块|系统|项目|网关|组件|接口|应用|端)|网关)"
                   r"|(?<![\w.-])([a-z][a-z0-9.-]{1,32})[ -](?:service|module|project|api)\b", re.I)
GLOBAL = re.compile(r"所有服务|全部服务|全项目|全团队|所有模块|整个团队|全局|全公司|"
                    r"\b(?:all services|across the team|project.wide|team.wide)\b", re.I)
ASSIGN = re.compile(r"(.{2,32}?)(?:以后|今后|接下来)?(?:改由|交给|由)([\w.-]{1,24}?)(?:来)?(?:负责|维护|接手)$")
WHEN = re.compile(r"(?:本周|下周|周|星期)[一二三四五六日天](?:上午|下午|晚上)?(?:[\d一二三四五六七八九十]+点)?")
COMMIT = re.compile(r"统一(?:改)?(?:使用|用|采用|换成|切换到)|(?:改用|采用|改成|改为|换成|迁到|定为|切换到|选用)|"
                    r"(?:以后|今后|从现在起|后续).{0,32}(?:使用|用|走|不再|不要再)|不再使用|不要再用|"
                    r"(?:缓存|数据库|消息队列|架构|接口|存储)(?:层)?(?:使用|用|走)|"
                    r"\b(?:standardiz[es]+ on|standardise on|will use|now use|switch(?:ed|ing) to|"
                    r"we (?:use|chose|adopted)|from now on|going forward)\b", re.I)
WORK = re.compile(r"帮我|请(?:给|把|用|为|在|将|实现|接入)|接入|集成|新增|搭建|实现|开发|部署|安装|配置|添加|重写|建表|引入|"
                  r"^(?:给|为|把|将|用|使用)|^(?:please |help me )?(?:add|use|install|set up|integrate|implement|"
                  r"configure|deploy|build|replace|switch|migrate)\b", re.I)
NON_ACTION = re.compile(r"[?？]|不要|不用|未使用|不再|不允许|不支持|禁用|禁止|别用|取消|移除|去掉|删除|替换掉|停用|"
                        r"删掉|卸载|下线|关闭|清理|废弃|检查|查看|看一下|看下|看看|复查|审查|只读|查一下|搜索|怎么|"
                        r"帮我读|帮我找|帮我查|有什么|现状|确认一下|迁移出|替代|迁移到|改掉|(?:从|把).{1,30}(?:迁|换|改)|"
                        r"迁出|迁走|比较|对比|分析|排查|评估|解释|调研|研究|文档|示例|了解|现有|为什么|如何|"
                        r"是否|建议|可能|考虑|如果|假如|提议|待定|暂定|讨论|或是|审批|测试一下|"
                        r"\b(?:remove|drop|disable|compare|evaluate|explain|document|investigate|avoid|"
                        r"without|instead|not|why|how|if|unless|or|maybe|example|existing|from|"
                        r"check|read|review|inspect|uninstall|debug|audit|research|describe|find|show)\b", re.I)
NEGATIVE = re.compile(r"不要|不得|不再|禁止|禁用|不用|取消|停用|放弃|移除|切勿|不使用|不采用|不选|"
                      r"\b(?:avoid|stop|no longer|not|never|ban|remove|disable|instead of)\b", re.I)


@dataclass(frozen=True)
class Choice:
    domain: str
    scope: str
    value: str
    literal: str

    @property
    def key(self):
        return f"policy.{self.domain}.{self.scope or 'all'}"


def _scope(sentence):
    if GLOBAL.search(sentence):
        return ""
    names = set()
    for match in SCOPE.finditer(sentence):
        label = match[1] or match[2]
        if match[1]:
            label = re.sub(r"^(?:以后|今后|团队|我们|帮我|请|给|把|在|为|将|所有|各个|接下来|让|对|从)+", "", label)
            label = re.split(r"用于|接入|集成|引入|给|为|在", label)[-1]
        if label.endswith("微服务"):
            continue
        if label.casefold() not in ("这个接口", "这个服务", "所有服务", "the", "this", "a", "our"):
            names.add(label.casefold())
    return next(iter(names), "") if len(names) <= 1 else None


def choice(sentence):
    clause = re.split(r"因为|由于|原因是|\bbecause\b", sentence, maxsplit=1, flags=re.I)[0].strip()
    if re.fullmatch(r"先?不做微服务了?[，,]\s*直接单体上线", clause):
        return Choice("architecture", "", "单体", "单体")
    # "从 Redis 改用 Caffeine" has one clear new target.
    changed = re.split(r"改用|换成|改为|切换到|改成|\bswitched to\b", clause, flags=re.I)
    target = changed[-1] if len(changed) == 2 else clause
    if NEGATIVE.search(target) or re.search(r"或|以及|同时|分别|[+&/]|、|\band\b|\bor\b", target, re.I):
        return None
    matches = list(TECH.finditer(target))
    scope = _scope(clause)
    if len(matches) != 1 or scope is None:
        return None
    literal = matches[0][0]
    value = ALIASES[literal.casefold()]
    domain = next(name for name, options in OPTIONS.items() if value in options)
    if domain == "cache" and re.search(r"队列|消息|锁|限流|会话|发布订阅|session|lock|queue|pubsub|rate.limit", clause, re.I):
        return None
    if value in ("Redis", "Valkey") and not re.search(r"缓存|cache|caching", clause, re.I):
        return None
    if domain == "architecture" and not re.search(r"架构|采用|改用|统一|architecture|monolith", clause, re.I):
        return None
    if domain == "architecture":
        value = {"microservices": "微服务", "monolith": "单体"}.get(value, value)
    return Choice(domain, scope, value, literal)


def candidate(message):
    """Produce a private proposal. Keep explicit topics and source wording."""
    if PRIVATE.search(message) or decision_cues._unsafe(message):
        return None
    explicit = decision_cues.extract(message)
    tag = TAG.match(message)
    raw = message[tag.end():] if tag else message
    statement = PREFIX.sub("", raw).strip(" 。.!！")
    if explicit:
        statement = handoff.fields(explicit[1])["decision"]
    elif re.search(r"^(?:请|帮我|麻烦|能不能|假如|例如|比如|示例|据说|建议|考虑|测试|能否|let me|please|can you)", statement, re.I):
        return None
    if not statement or len(statement) > 320 or re.search(r"[\n。；;]|[?？]", statement):
        return explicit
    owner = ASSIGN.fullmatch(statement)
    if owner and (decision_cues.AMBIGUOUS.search(owner[2]) or decision_cues.UNNAMED.fullmatch(owner[2])):
        return None
    release = WHEN.search(statement) and re.search(r"发布|上线|交付|发版", statement)
    arch = re.fullmatch(r"先?不做微服务了?[，,]\s*直接单体上线", statement)
    if not explicit and not (owner or arch or COMMIT.search(statement) or
                             (release and re.search(r"改到|调整到|定在|推迟到|提前到|确定", statement))):
        return None
    if not explicit and re.search(r"^(?:我|个人)(?!们)|[要想]不要|要不|建议|我觉得|打算|计划|暂时|可以|试试|先试|"
                                  r"比如|例如|需要|有人说|曾经|原来|之前|以前|原本|昨天|去年|过去|应该|记得|"
                                  r"讨论|如何|想问|要是|文档|示例|[“”]|^\s*switch to\b", statement, re.I):
        return None
    if not explicit and not (owner or arch or release or TECH.search(statement) or
                             re.search(r"接口|鉴权|认证|规范|架构|命名|分支|发布|审批|版本|格式|流程|协议|权限", statement)):
        return None
    options = choice(statement)
    if tag:
        key = (tag[1] or tag[2]).strip()
    elif owner:
        key = "policy.owner." + owner[1].casefold()
    elif options:
        key = options.key
    elif arch:
        key = "policy.architecture.all"
    elif release and (scope := _scope(statement)):
        key = "policy.release." + scope
    else:
        key = statement
    if not key or len(key) > 120 or key.startswith("compat-"):
        return None
    if explicit:
        return key, explicit[1], 0
    parts = decision_cues.REASON.split(statement, maxsplit=1)
    record = "决定：" + parts[0].rstrip("，, ")
    if len(parts) > 1:
        record += "\n原因：" + parts[1].strip()
    if owner:
        record += "\n负责人：" + owner[2]
    if not handoff.fields(record):
        return None
    return key, record, 0


def model_candidate(message, spans):
    """Model output can only point at literal substrings of this user message."""
    from . import decision_semantics as ds

    if spans.get("kind") not in ("decision", "change") or not ds.admissible(spans, message):
        return None
    key, record, used = ds.render(spans, message)
    statement = handoff.fields(record)["decision"]
    option = choice(statement)
    if option and not TAG.match(message) and option == choice(message):
        key = option.key
    return key, record, used


def interpret(store, workspace, authorization, body, model):
    """Separate double opt-in. Recheck permission after the network call."""
    from . import decision_drafts, decision_scan, decision_semantics

    with store.transaction() as db:
        _, room = decision_scan._authorize(store, db, workspace, authorization, body)
    message = text(body.get("text"), 1000).strip()
    spans = None
    if (not PRIVATE.search(message) and not candidate(message) and decision_semantics.eligible(message)
            and not re.search(r"[?？]|^请|帮我|^please\b", message, re.I)):
        spans = model([(message, None)]).get(0)
    with store.transaction(write=True) as db:
        actor, room = decision_scan._authorize(store, db, workspace, authorization, body)
        result = model_candidate(message, spans) if spans else None
        return decision_drafts.capture_candidate(db, actor, room, message, result, {"kind": "live", "spans": spans})


def check(db, actor, body):
    room = rooms.room_id(body.get("room_id"))
    rooms.require_member(db, actor, room)
    task = text(body.get("task"), 2000).strip()
    clear = {"room_id": room, "conflict": None}
    if PRIVATE.search(task) or NON_ACTION.search(task) or not WORK.search(task) or TAG.match(task):
        return clear
    requested = choice(task)
    if not requested or len(list(TECH.finditer(task))) != 1:
        return clear
    # Match the specific service before a room-wide default. Only visible,
    # current decisions can participate, including after evidence withdrawal.
    default = f"policy.{requested.domain}.all"
    keys = list(dict.fromkeys([requested.key, default, *TOPICS[requested.domain]]))
    view = room_history.states(db, actor, {"room_id": room, "keys": keys, "history": False})
    by_key = {entry["key"]: entry["current"] for entry in view["states"]}
    # Honor explicit legacy topics only when there is one unambiguous rule.
    if default not in by_key and requested.key not in by_key and len(by_key) > 1:
        return clear
    for key in keys:
        current = by_key.get(key)
        if not current or current["kind"] != "decision":
            continue
        fields = handoff.fields(current["assertion"])
        if not fields:
            return clear
        value = choice(fields["decision"])
        expected = key if key.startswith("policy.") else default
        if not value or value.key != expected or value.value == requested.value:
            return clear
        replacement = value.value
        if requested.literal.isascii() and requested.domain == "architecture":
            replacement = {"微服务": "microservices", "单体": "monolith"}[replacement]
        return {"room_id": room, "conflict": {
            "key": key, "revision_id": current["revision_id"], "decision": fields["decision"],
            "reason": fields.get("reason"), "recorded_by": current["author"],
            "requested": requested.literal, "current": replacement,
        }}
    return clear
