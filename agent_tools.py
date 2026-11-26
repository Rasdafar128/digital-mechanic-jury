"""Bounded tool routing for a mechanic's chat. Registration always requires a separate consent."""
import json
import os
import re
from dataclasses import dataclass
import model_client


def normalized_request(question):
    query = question.casefold().replace("ё", "е").strip()
    return re.sub(r"^(?:(?:пожалуйста|а|теперь|тогда|давай|можешь|можете|хочу)\b[\s,]+)+", "", query)


_CHECK = r"(?:проверк\w*|диагностик\w*|сеанс\w*|результат\w*|индекс\w*(?:\s+аномали\w*)?|anomaly_score)"
_PREVIOUS = rf"(?:предыдущ|прошл)\w*(?:\s+успешн\w*)?(?:\s+{_CHECK})?"
CHECK_COMPARISON = re.compile(
    rf"(?:сравни(?:те|ть)?\s+(?:(?:(?:эту|этот|текущ\w*|выбранн\w*)\s+)?{_CHECK}\s+)?(?:с|со)\s+{_PREVIOUS}"
    rf"|(?:как|на\s*сколько)\s+(?:изменился|вырос|снизился)\s+индекс(?:\s+аномалии)?"
    rf"(?:\s+(?:с|после|по\s+сравнению\s+с)\s+{_PREVIOUS})?)[?.!\s]*"
)


@dataclass(frozen=True)
class Tool:
    name: str
    purpose: str
    request_pattern: str = ""
    subject_pattern: str = ""
    standalone_pattern: re.Pattern | None = None

    def requested(self, text):
        if self.standalone_pattern and self.standalone_pattern.fullmatch(text):
            return True
        return bool(self.request_pattern and re.match(self.request_pattern, text)
                    and re.search(self.subject_pattern, text))


TOOLS = (
    Tool("diagnose", "Получить свежий результат акустической проверки выбранной сессии",
         r"(?:(?:запуст(?:и|ите|ить)|повтор(?:и|ите|ить)|выполн(?:и|ите|ить))\s+(?:диагност|проверк)"
         r"|получ(?:и|ите|ить)\s+(?:новый\s+|свежий\s+)?результат"
         r"|покаж(?:и|ите)\s+результат\s+ml\b|вызов(?:и|ите)\s+ml\b|проверь(?:те)?\s+двигатель\b)"),
    Tool("draft", "Подготовить черновик заявки ТОиР для проверки механиком",
         r"(?:созда(?:й|йте|ть)|оформ(?:и|ите|ить)|подготов(?:ь|ьте|ить)|"
         r"сформир(?:уй|уйте|овать)|состав(?:ь|ьте|ить)|завед(?:и|ите)|завести)\b",
         r"\b(?:заявк|дефектовк|наряд)"),
    Tool("history", "Посмотреть сохранённые проверки и заявки конкретной машины",
         r"(?:покаж(?:и|ите)|показать|посмотр(?:и|ите|еть)|откр(?:ой|ойте|ыть)|сравни(?:те|ть)?|"
         r"вывед(?:и|ите)|расскажи(?:те)?|история|динамика|предыдущие|прошлые|последние|"
         r"что\s+было|какие\s+(?:были|заявки)|были\s+ли)\b",
         r"^(?:(?:покаж(?:и|ите)|откр(?:ой|ойте)|были\s+ли|какие(?:\s+были)?)\s+(?:уже\s+)?(?:заявки|квитанции))\b"
         r"|\b(?:истори\w*|динамик\w*(?=\s*(?:$|[?.!]|провер|индекс|аномал|состояни|anomaly_score|по\s+машин))"
         r"|(?:предыдущ|прошл|последн)\w*\s+(?:проверк|диагност|сесси|заявк|результат)\w*|что было раньше)\b",
         CHECK_COMPARISON),
    Tool("manual", "Ответить по документации на двигатель или объяснить полученный отчёт"),
)


def choose(question, calls=None):
    query = normalized_request(question)
    requested = [tool.name for tool in TOOLS if tool.requested(query)]
    name = requested[0] if requested else "manual"
    base, model = os.getenv("MODEL_BASE_URL"), os.getenv("MODEL_ID")
    if base and model and os.getenv("MODEL_TOOL_ROUTING", "1") == "1":
        allowed = {t.name: t.purpose for t in TOOLS if t.name != "draft" or "draft" in requested}
        messages = [{"role": "system", "content": "Выбери один инструмент для запроса механика. Ответ только имя. "
                      + json.dumps(allowed, ensure_ascii=False)}, {"role": "user", "content": question}]
        try:
            payload = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 12}
            response = model_client.complete(base, payload, stage="routing", timeout=5, calls=calls)
            content = response["choices"][0]["message"]["content"]
            selected = content.strip() if isinstance(content, str) else None
            # The model sees the same tool descriptions for technical questions,
            # but an unrelated prediction cannot open history or rerun an ML check.
            if selected in requested or (selected == "manual" and not requested):
                return selected
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
    return name
