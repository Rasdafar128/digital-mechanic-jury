"""Bounded tool routing for a mechanic's chat. Registration always requires a separate consent."""
import json
import os
import re
from dataclasses import dataclass
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class Tool:
    name: str
    purpose: str
    cues: tuple


TOOLS = (
    Tool("diagnose", "Получить свежий результат акустической проверки выбранной сессии",
         ("получи результат", "запусти диагност", "повтори диагност", "покажи результат ml", "вызови ml", "проверь двигатель")),
    Tool("draft", "Подготовить черновик заявки ТОиР для проверки механиком",
         ("созда", "оформ", "подготов", "сформир", "состав", "заведи")),
    Tool("history", "Посмотреть сохранённые проверки и заявки конкретной машины",
         ("истори", "предыдущ", "прошлы", "динамик", "раньше")),
    Tool("manual", "Ответить по документации на двигатель или объяснить полученный отчёт", ()),
)


def choose(question):
    query = question.casefold().replace("ё", "е")
    score = {tool.name: sum(cue in query for cue in tool.cues) for tool in TOOLS}
    wants_draft = bool(score["draft"] and re.search(r"заявк|дефектовк|наряд", query)
                       and not re.search(r"\bне\b|\bкак\b", query))
    if not wants_draft:
        score["draft"] = 0
    name = max(score, key=score.get) if any(score.values()) else "manual"
    # A model can propose a read-only tool or the same explicitly requested draft.
    base, model = os.getenv("MODEL_BASE_URL"), os.getenv("MODEL_ID")
    if base and model and os.getenv("MODEL_TOOL_ROUTING", "1") == "1":
        allowed = {t.name: t.purpose for t in TOOLS if t.name != "draft" or wants_draft}
        messages = [{"role": "system", "content": "Выбери один инструмент для запроса механика. Ответ только имя. "
                      + json.dumps(allowed, ensure_ascii=False)}, {"role": "user", "content": question}]
        headers = {"Content-Type": "application/json"}
        if os.getenv("MODEL_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["MODEL_API_KEY"]
        try:
            request = Request(base.rstrip("/") + "/chat/completions",
                              data=json.dumps({"model": model, "messages": messages, "temperature": 0,
                                               "max_tokens": 12}).encode(), headers=headers)
            with urlopen(request, timeout=5) as response:
                selected = json.loads(response.read(32000))["choices"][0]["message"]["content"].strip()
            if selected in allowed:
                return selected
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    return name
