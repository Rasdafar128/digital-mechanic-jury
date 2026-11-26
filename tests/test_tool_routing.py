import io
import json
import os
import unittest
from unittest.mock import patch

import agent_tools


class ToolRouting(unittest.TestCase):
    def test_model_cannot_override_requested_operation(self):
        examples = (
            ("Почему это опасно?", "history", "manual"),
            ("Какой зазор на впуске?", "diagnose", "manual"),
            ("Как часто повторять диагностику?", "diagnose", "manual"),
            ("Не создавай заявку на дефектовку", "draft", "manual"),
            ("Как создать заявку?", "draft", "manual"),
            ("Почему термостат открывается раньше?", "history", "manual"),
            ("Покажи динамику давления масла при прогреве", "history", "manual"),
            ("Сравни давление масла с нормативом", "history", "manual"),
            ("Как изменился индекс вязкости масла при нагреве?", "history", "manual"),
            ("Сравни эту проверку с предыдущей", "manual", "history"),
            ("Как изменился индекс с прошлой проверки?", "manual", "history"),
            ("А сравни с предыдущей успешной проверкой", "diagnose", "history"),
            ("А на какой странице?", "history", "manual"),
            ("Пожалуйста, покажи историю машины", "history", "history"),
            ("Что было на прошлой проверке?", "diagnose", "history"),
            ("Пожалуйста, запусти диагностику", "history", "diagnose"),
            ("Сформируй заявку на дефектовку", "manual", "draft"),
            ("Можешь открыть предыдущие заявки?", "history", "history"),
            ("Какие заявки уже были по машине?", "manual", "history"),
            ("Были ли заявки?", "manual", "history"),
            ("Покажи квитанции", "manual", "history"),
            ("Откуда это?", None, "manual"),
        )
        config = {"MODEL_BASE_URL": "http://test/v1", "MODEL_ID": "test", "MODEL_TOOL_ROUTING": "1"}
        with patch.dict(os.environ, config):
            for question, prediction, expected in examples:
                data = {"choices": [{"message": {"content": prediction}}]}
                response = io.BytesIO(json.dumps(data).encode())
                with self.subTest(question=question), patch("model_client.urlopen", return_value=response) as send:
                    self.assertEqual(agent_tools.choose(question), expected)
                    send.assert_called_once()
                    chat = json.loads(send.call_args.args[0].data)["messages"]
                    self.assertEqual(chat[1]["content"], question)
