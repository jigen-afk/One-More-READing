"""Route a single submitted question; external calls require public input."""

import re

import httpx

from .providers import ProviderError, post_json

MODES = {
    "search": "只找、列出、定位或展示已有的阅读材料，不要求解释。",
    "rag": "围绕单一主题或作品提问、归纳已有材料，或无法判断。",
    "agent": "跨作品比较、关联两个主题，或需要分多步追查和核对证据。",
}
LOCAL_ONLY = re.compile(r"(?:不要|禁止|别|不必|不用)(?:.{0,5})?(?:联网|上网|外部检索|搜索网页)|只(?:查|用|看)(?:我|本地|个人)")
EXPLICIT = re.compile(r"(?:^|[，。；！？,;\n]|并|再|同时)\s*(?:请\s*)?(?:帮我\s*)?(?:联网|上网|在网上|网上|用网页|用外部资料|外部检索|查公开资料|查网页)\s*(?:查找|查一下|查一查|查询|查|搜索|搜一下|搜|检索|找一下|找|补充|补查)?\s*[：:]?\s*")
TITLE_QUERY = re.compile(r"《([^》\r\n]{1,100})》")
PUBLIC_BOOK = re.compile(r"谁(?:写|著)的|作者是谁|作者介绍|出版于|哪年出版|出版时间|创作背景|时代背景")
PRIVATE = re.compile(r"我的|我说|我写|我的?笔记|我的?划线|刚才|上一轮|私密|密钥|密码|token|(?:https?://)|@", re.IGNORECASE)
COLLECT = re.compile(r"^(?:请|帮我|请帮我)?\s*只?(?:找(?:出|到|一下)?|查找|列出|展示|定位|看看).*(?:笔记|划线|摘录|材料|原文)")
COMPARE = re.compile(r"比较|对比|联系|异同|区别|差异|相似|关联|共同点|不同点|交叉核对")
QUOTED_TEXT = re.compile(r'“[^”]*”|「[^」]*」|『[^』]*』|"[^"]*"|`[^`]*`')


def public_request(question):
    """Return whether public search was requested and the only text it may send."""
    if LOCAL_ONLY.search(question):
        return False, None
    command = question.lstrip("*_ ")
    # Mask quoted instructions without changing offsets or swallowing book titles.
    masked = QUOTED_TEXT.sub(lambda match: "_" * len(match[0]), command)
    match = EXPLICIT.search(masked)
    if match:
        query = command[match.end():].splitlines()
        if not query:
            return True, None
        phrase = re.split(r"[；;。]|结合|顺便|并回答|并总结", query[0], maxsplit=1)[0].strip(" ？?！!*_")
        titles = list(dict.fromkeys(TITLE_QUERY.findall(phrase)))
        if titles:
            phrase = " ".join(titles[:2])
        # Only the explicitly designated search phrase, never the surrounding conversation.
        if not phrase or len(phrase) > 120 or PRIVATE.search(phrase):
            return True, None
        return True, phrase
    titles = TITLE_QUERY.findall(masked)
    if len(titles) == 1 and PUBLIC_BOOK.search(masked) and not PRIVATE.search(masked):
        return True, titles[0]
    return False, None


class JevIntent:
    url = "https://api.typesafe.ai/v1/systemone"

    def __init__(self, token, model="jev-latest", client=None):
        self.token, self.model, self.client = token, model, client

    def __call__(self, question):
        body = {
            "state": question[:600],
            "model": self.model,
            "questions": {
                "intent": {
                    "type": "choice", "criteria": MODES,
                    "instructions": "判断这条中文阅读请求的主要意图。只在三个候选中选择。",
                },
            },
        }
        try:
            if self.client is None:
                with httpx.Client(timeout=2.5, follow_redirects=False) as client:
                    payload = post_json(client, self.url, self.token, body, "Jev")
            else:
                payload = post_json(self.client, self.url, self.token, body, "Jev")
            answer = payload["answers"]["intent"]
            choice = answer["choice"]
            confidence = answer.get("confidence")
            if (answer["type"] == "choice" and choice in MODES and type(confidence) in (int, float)
                    and 0.75 <= confidence <= 1):
                return choice
        except (ProviderError, KeyError, TypeError, AttributeError):
            return None
        return None


def choose_route(question, *, model_available, classifier=None, save_requested=False):
    if save_requested:
        return "search", "personal", None, "save"
    external, keywords = public_request(question)
    if external:
        mixed = question.lstrip("*_ ").startswith(("结合", "请结合")) or bool(
            re.search(r"我的(?:阅读|笔记|划线)|结合.{0,8}(?:笔记|划线)", question)
        )
        if not mixed:
            return "search", "free", keywords, "external"
        scope, intent = "expanded", "review_with_external"
    else:
        scope, intent = "personal", "review"
    if not model_available or COLLECT.search(question):
        mode = "search"
    elif COMPARE.search(question):
        mode = "agent"
    elif classifier and not external and not LOCAL_ONLY.search(question):
        classified = classifier(question)
        mode = classified if classified in MODES else "rag"
    else:
        mode = "rag"
    return mode, scope, keywords, intent
