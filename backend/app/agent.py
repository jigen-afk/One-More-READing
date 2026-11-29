import hashlib
import json
import re
from pathlib import Path
from time import monotonic
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from .providers import ProviderError
from .retrieval import TITLE
from .review_protocol import ACTION_FORMAT, ANSWER_FORMAT, SYS_POLICY, normalize
from .settings import ROOT

SAVE = re.compile(r'^(?:请\s*)?(?:把\s*)?[“「"](.{1,6000}?)[”」"]\s*(?:保存|记下|记下来)(?:到(?:当前|这个|本)议题)?[。！!\s]*$', re.DOTALL)
SAVE_CLAIM = re.compile(r"已(?:经)?[\s为你帮]*?(?:保存|记下|记录|添加|存入|写入|创建)|(?:保存|记录|写入)成功|saved|successfully recorded", re.IGNORECASE)
QUOTED = re.compile(r'“([^”]+)”|「([^」]+)」|『([^』]+)』|"([^"\n]+)"')
COMPARISON = re.compile(r"比较|对比|联系|异同|区别|差异|相似|关联|共同点|不同点")
FOLLOWUP_COMPARISON = re.compile(r"^[\s*_]*(?:和|与|跟|对照)\s*《")


class RunStopped(Exception):
    pass


class ReviewState(TypedDict):
    evidence: list
    command: dict
    result: dict | None
    clarification: str | None


class SkillRegistry:
    names = ("recover-reading-context", "compare-across-books")

    def __init__(self, root: Path = ROOT / "skills" / "reading"):
        self.entries = {}
        for name in self.names:
            text = (root / name / "SKILL.md").read_text(encoding="utf-8")
            if len(text) > 4000 or f"name: {name}\n" not in text:
                raise ValueError(f"Invalid reading skill: {name}")
            self.entries[name] = (hashlib.sha256(text.encode()).hexdigest(), text.split("---", 2)[2].strip())

    def versions(self):
        return {name: item[0] for name, item in self.entries.items()}


def make_result(evidence=(), answer="", citations=(), limitation=None, receipt=None, external=()):
    return {"answer": answer, "evidence": list(evidence), "citations": list(citations),
            "limitation": limitation, "receipt": receipt, "external_material": list(external)}


class Review:
    def __init__(self, row, data, runtime, model, weread, skills, history, *, public_search=None):
        self.row = row
        self.data = data
        self.runtime = runtime
        self.model = model
        self.weread = weread
        self.public_search = public_search
        self.skills = skills
        self.history = history
        self.input = row["request"]["input"]
        self.config = row["request"]["config"]
        self.owner = row["owner_id"]
        self.topic = row["topic_id"]
        self.question = self.input["question"]
        self.followup = (row["continuation"] or {}).get("answer")
        self.mode = self.input["mode"]
        self.deadline = monotonic() + 60
        self.trace = []
        self.external = []
        self.warning = None
        self.last_searches = set()
        self.loaded = {}
        self.calls = 0
        self.tools = 0
        self.tokens = 0
        self.no_progress = 0
        self.repair = 0
        self.force_answer = self.mode == "rag"
        self.book_scope = self.data.resolve_named_book(self.owner, self.question)
        self.book_recall = self.data.is_book_recall(self.question)
        self.comparison = self.comparison_books()
        if self.comparison:
            self.book_scope = None
            self.book_recall = False

    def comparison_books(self):
        titles = list(dict.fromkeys(TITLE.findall(self.question)))
        if not COMPARISON.search(self.question):
            return {}
        if len(titles) == 1 and self.topic and FOLLOWUP_COMPARISON.search(self.question):
            topic_title = self.data.get_topic(self.owner, self.topic)["title"]
            prior_questions = [topic_title, *(item["question"] for item in reversed(self.history))]
            for question in prior_questions:
                prior = TITLE.findall(question)
                if len(prior) == 1 and prior[0] not in titles and not FOLLOWUP_COMPARISON.search(question):
                    titles.insert(0, prior[0])
                    break
        if len(titles) != 2:
            return {}
        return {title: self.data.resolve_named_book(self.owner, title) for title in titles}

    def check(self):
        if not self.runtime.current(self.row):
            raise RunStopped()

    def valid(self, evidence):
        compared = set(self.comparison.values()) - {None}
        return [
            item for item in evidence
            if (not self.book_scope or item.get("book_id") == self.book_scope)
            and (not self.comparison or item.get("book_id") in compared)
            and (not self.book_recall or item.get("source_kind") == "annotation")
            and self.data.validate_evidence(self.owner, item)
        ]

    def merge(self, previous, additions):
        unique = {}
        size = 0
        for item in self.valid([*previous, *additions]):
            key = item["evidence_id"]
            if key not in unique:
                size += len(item["quote"])
                if size > 22000 or len(unique) >= 20:
                    break
                locator = item.get("locator") or {}
                unique[key] = {**item, "start": locator.get("start"), "end": locator.get("end")}
        return list(unique.values())

    def tool(self, name, count, **fields):
        self.tools += 1
        event_id = uuid4().hex
        self.trace.append({"kind": "tool", "name": name, "count": count, "event_id": event_id, **fields})
        return event_id

    def observed(self, name, payload):
        event_id = self.tool(name, len(payload))
        return [{**item, "read_event_id": event_id} for item in payload]

    def search(self, query):
        digest = hashlib.sha256(query.encode()).hexdigest()
        if not query or digest in self.last_searches:
            return []
        self.check()
        self.last_searches.add(digest)
        if self.book_recall:
            results = self.data.book_annotations(self.owner, self.book_scope) if self.book_scope else []
        elif self.comparison:
            results = [
                item for book_id in self.comparison.values() if book_id
                for item in self.data.search(self.owner, query, limit=4, topic_id=self.topic, book_id=book_id)
            ]
        else:
            results = self.data.search(self.owner, query, limit=8, topic_id=self.topic, book_id=self.book_scope)
        return self.observed("search_annotations", results)

    def collect_comparison(self):
        available = sum(book_id is not None for book_id in self.comparison.values())
        limit = 14 if available == 1 else 10
        material = []
        for book_id in self.comparison.values():
            if book_id:
                found = self.data.book_annotations(self.owner, book_id, limit=limit)
                if not found:
                    found = self.data.search(
                        self.owner, self.question, limit=limit, topic_id=self.topic, book_id=book_id,
                    )
                material.extend(found)
        return self.observed("read_comparison_books", material)

    def run(self):
        self.check()
        if match := SAVE.fullmatch(self.question.strip()):
            if self.topic:
                self.tool("create_note", 1)
                self.check()
                operation = self.row["id"] + ":1"
                try:
                    note = self.data.save_note(self.owner, match[1], self.topic, operation)
                except TimeoutError:
                    self.check()
                    self.trace.append({"kind": "write", "status": "receipt_recovery"})
                    note = self.data.save_note(self.owner, match[1], self.topic, operation)
                return make_result(answer="已保存到当前议题。", receipt={
                    "note_id": note["id"], "version": note.get("version"),
                }), None
            return make_result(limitation="请先打开要保存到的议题，再发送保存请求。"), None

        if self.config.get("intent") == "external":
            self.find_external()
            return make_result(limitation=self.warning, external=self.external), None

        saved = self.runtime.load_checkpoint(self.row)
        saved = saved if saved and saved.get("version") == 1 else None
        if saved:
            initial = self.restore_node(saved)
        else:
            initial = self.merge([], self.collect_comparison() if self.comparison else self.search(self.question))
            if self.followup:
                initial = self.merge(initial, self.search(self.followup))
        self.find_external()
        if self.comparison:
            linked = [book_id for book_id in self.comparison.values() if book_id]
            if len(linked) > len(set(linked)):
                return make_result(initial, limitation="这两个书名匹配到了同一本书，请确认要比较的另一本。"), None
            covered = {item["book_id"] for item in initial}
            missing = [title for title, book_id in self.comparison.items() if book_id not in covered]
            if missing:
                present = [title for title, book_id in self.comparison.items() if book_id in covered]
                prefix = f"已找到{'、'.join(present)}的材料。" if present else ""
                limitation = f"{prefix}暂未找到{'、'.join(missing)}的可核对材料，无法据此比较。"
                return make_result(initial, limitation=self.combine(limitation), external=self.external), None
        if self.book_recall and not initial:
            limitation = ("这本书没有可用的划线或想法。" if self.book_scope
                          else "无法在书库里唯一匹配这本书，请核对书名或先导入记录。")
            return make_result(limitation=self.combine(limitation), external=self.external), None
        if self.mode == "search" or self.model is None:
            limitation = "模型未配置，已展示可核验的阅读材料。" if self.mode != "search" else None
            if not initial and not self.external:
                limitation = "未找到相关阅读材料。" + (limitation or "")
            return make_result(initial, limitation=self.combine(limitation), external=self.external), None
        if not initial and self.mode == "rag":
            return make_result(limitation=self.combine("未找到能支持回答的阅读材料。"),
                               external=self.external), None

        if self.mode == "rag" and not saved and not self.book_recall:
            for candidate in list(initial)[:3]:
                if candidate.get("passage_id"):
                    self.check()
                    added = self.data.read_context(self.owner, candidate["passage_id"], radius=1)
                    initial = self.merge(initial, self.observed("read_source_context", added))
        self.checkpoint_node({"evidence": initial})
        graph = StateGraph(ReviewState)
        graph.add_node("reason", self.reason)
        graph.add_node("apply", self.apply)
        graph.add_node("checkpoint", self.checkpoint_node)
        graph.add_edge(START, "reason")
        graph.add_edge("reason", "apply")
        graph.add_edge("checkpoint", "reason")
        graph.add_conditional_edges("apply", lambda state: END if
                                    state["result"] is not None or state["clarification"] else "checkpoint")
        state = graph.compile().invoke({"evidence": initial, "command": {},
                                        "result": None, "clarification": None},
                                       config={"recursion_limit": 24})
        return state["result"], state["clarification"]

    def checkpoint_node(self, state):
        ref_keys = ("evidence_id", "source_kind", "source_id", "source_version", "content_hash", "read_event_id")
        value = {
            "version": 1,
            "refs": [{key: item.get(key) for key in ref_keys} for item in state["evidence"]],
            "search_hashes": sorted(self.last_searches),
            "loaded": sorted(self.loaded),
            "trace": self.trace,
            "calls": self.calls,
            "tools": self.tools,
            "tokens": self.tokens,
            "no_progress": self.no_progress,
            "repair": self.repair,
            "force_answer": self.force_answer,
            "remaining": max(0, self.deadline - monotonic()),
        }
        if not self.runtime.save_checkpoint(self.row, value):
            raise RunStopped()
        return {}

    def restore_node(self, saved):
        evidence = []
        for ref in saved["refs"]:
            item = self.data.resolve_evidence(self.owner, ref)
            if item:
                evidence.append({**item, "read_event_id": ref["read_event_id"]})
        self.last_searches = set(saved["search_hashes"])
        self.calls, self.tools, self.tokens = saved["calls"], saved["tools"], saved["tokens"]
        self.no_progress, self.repair, self.force_answer = saved["no_progress"], saved["repair"], saved["force_answer"]
        self.trace = [*saved["trace"], {"kind": "checkpoint", "status": "restored"}]
        self.deadline = monotonic() + min(saved["remaining"], 60)
        for name in saved["loaded"]:
            entry = self.skills.entries.get(name)
            if entry and self.config["skills"].get(name) == entry[0]:
                self.loaded[name] = entry[1]
        return self.merge([], evidence)

    def combine(self, text):
        return " ".join(filter(None, [text, self.warning])) or None

    def find_external(self):
        if self.input["scope"] == "personal":
            return
        public_provider = self.public_search if self.config.get("intent") in {"external", "review_with_external"} else None
        weread_provider = self.weread if self.config["external_search"] else None
        if not public_provider and not weread_provider:
            self.warning = "外部检索未启用。"
            return
        keywords = self.input.get("public_keywords")
        if not keywords:
            self.warning = "请提供可以公开检索的关键词，例如「联网搜索：卡尔维诺」。"
            return
        self.check()
        errors = []
        providers = []
        if public_provider:
            providers.append(("search_public", public_provider.search))
        if weread_provider:
            providers.append(("search_external_catalog", weread_provider.search_public_books))
        for name, method in providers:
            self.check()
            try:
                items = method(keywords)
                self.tool(name, len(items))
                self.external.extend(items)
            except ProviderError as error:
                self.tool(name, 0, status=error.code)
                errors.append(error.detail)
        if self.external:
            # Result cards remain separate from evidence passed to the answer model.
            self.warning = "外部材料只作线索，未核对完整正文。"
        elif errors:
            self.warning = " ".join(errors)
        else:
            self.warning = "这次外部检索没有找到结果。可以换一个书名或关键词。"

    def reason(self, state):
        self.check()
        evidence = self.valid(state["evidence"])
        call_limit = 2 if self.mode == "rag" else 6
        if self.calls >= call_limit or monotonic() >= self.deadline or self.tokens >= 48000:
            return {"evidence": evidence, "command": {"action": "stop"}}
        self.force_answer = self.force_answer or self.book_recall or self.tools >= 8 or self.calls >= call_limit - 1
        self.calls += 1
        system = SYS_POLICY + ANSWER_FORMAT
        if self.book_recall:
            system += "用户在回顾这本书中的个人记录。按主题归纳已划线或写了想法的地方；划线不证明认同、喜欢或划线原因。"
        if self.comparison:
            system += "这是议题中的两书比较。按 comparison_books 区分两边的来源，联系必须有两边的证据；注明推断及材料限度。"
        if not self.force_answer:
            system += ACTION_FORMAT
        if self.repair:
            system += "上次输出未通过核验。只输出 answer 和 sources，引用编号必须来自当前列表。"
        allowed_skills = self.config["skills"] or {}
        if allowed_skills and self.calls == 1 and self.mode == "agent":
            selected = "compare-across-books" if self.comparison or re.search(r"比较|对照|跨书|异同", self.question) else "recover-reading-context"
            self.load_skill(selected)
        prompt = {
            "question": self.question, "clarification_answer": self.followup,
            "recent_user_questions": self.history,
            "evidence": [{"n": index, **{key: item.get(key) for key in
                          ("evidence_id", "quote", "source_kind", "chapter", "passage_id",
                           "speaker_kind", "reader_relation", "alignment_status", "locator", "book_id")}}
                         for index, item in enumerate(evidence, 1)],
            "skills_loaded": self.loaded,
        }
        if self.comparison:
            prompt["comparison_books"] = self.comparison
        try:
            command = self.model([{"role": "system", "content": system},
                                  {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}])
            if not isinstance(command, dict):
                raise ProviderError("invalid_response", "模型响应不是结构化对象。")
        except ProviderError as error:
            command = {"action": "stop", "reason": error.detail, "error": error.code}
            self.trace.append({"kind": "model", "status": error.code})
        usage = command.get("_usage_total_tokens")
        if type(usage) is int and usage >= 0:
            self.tokens += usage
        self.trace.append({"kind": "model", "call": self.calls, "tokens": usage if type(usage) is int else None})
        self.check()
        return {"evidence": evidence, "command": normalize(command, evidence)}

    def retry_answer(self, evidence):
        if self.repair or not evidence:
            return None
        self.repair += 1
        self.force_answer = True
        return {"evidence": evidence}

    def load_skill(self, name):
        entry = self.skills.entries.get(name)
        if entry and self.config["skills"].get(name) == entry[0] and name not in self.loaded:
            self.loaded[name] = entry[1]
            self.tool("load_skill", 1, name_version=entry[0])
            return True
        return False

    def apply(self, state):
        self.check()
        evidence = self.valid(state["evidence"])
        if len(evidence) != len(state["evidence"]):
            return {"result": make_result(evidence, limitation="来源在回顾期间已更新，请重新回顾。")}
        command = state["command"]
        action = command.get("action")
        if action == "stop":
            if command.get("error") == "invalid_response" and (retry := self.retry_answer(evidence)):
                return retry
            return {"result": make_result(evidence, limitation=self.combine(
                command.get("reason") or "本轮已达到回顾预算，以下是已核验的材料。"),
                external=self.external)}
        if action == "answer":
            answer = command.get("answer")
            raw = command.get("citations")
            by_id = {item["evidence_id"]: item for item in evidence}
            if (isinstance(answer, str) and 0 < len(answer) <= 8000 and not SAVE_CLAIM.search(answer)
                and isinstance(raw, list) and 0 < len(raw) <= 20
                and all(isinstance(item, dict) and isinstance(item.get("evidence_id"), str)
                        and item["evidence_id"] in by_id for item in raw)
                and (not self.comparison or set(self.comparison.values()) <= {
                    by_id[item["evidence_id"]]["book_id"] for item in raw
                })
                and all(any(next(part for part in quoted if part) in by_id[item["evidence_id"]]["quote"]
                            for item in raw) for quoted in QUOTED.findall(answer))):
                citations = [{"evidence_id": key, "locator": by_id[key].get("locator")}
                             for key in dict.fromkeys(item["evidence_id"] for item in raw)]
                return {"result": make_result(evidence, answer, citations,
                                              self.warning, external=self.external)}
            self.trace.append({"kind": "validation", "status": "invalid_citations"})
            if retry := self.retry_answer(evidence):
                return retry
            return {"result": make_result(evidence, limitation=self.combine(
                "证据不足或引用未通过核验，已保留能核验的材料。"), external=self.external)}
        if self.force_answer:
            self.trace.append({"kind": "validation", "status": "answer_expected"})
            if retry := self.retry_answer(evidence):
                return retry
            return {"result": make_result(evidence, limitation=self.combine("模型未给出可核验的回答。"),
                                          external=self.external)}
        if action == "clarify" and not self.followup:
            question = command.get("question")
            if isinstance(question, str) and question.strip():
                return {"clarification": "要继续核对哪本书、哪个版本或哪段材料？"}
        before = len(evidence)
        loaded = False
        if action == "search" and isinstance(command.get("query"), str):
            evidence = self.merge(evidence, self.search(command["query"].strip()[:400]))
        elif action == "read" and isinstance(command.get("passage_id"), str):
            pid = command["passage_id"]
            if any(item.get("passage_id") == pid for item in evidence):
                result = self.data.read_context(self.owner, pid, radius=1)
                evidence = self.merge(evidence, self.observed("read_source_context", result))
        elif action == "load_skill" and isinstance(command.get("name"), str):
            loaded = self.load_skill(command["name"])
        else:
            self.trace.append({"kind": "validation", "status": "action_rejected"})
        self.no_progress = 0 if len(evidence) > before or loaded else self.no_progress + 1
        if self.no_progress and evidence:
            self.force_answer = True
            return {"evidence": evidence}
        if self.no_progress >= 2:
            return {"result": make_result(evidence, limitation=self.combine("补查未获得新证据。"),
                                          external=self.external)}
        return {"evidence": evidence}
