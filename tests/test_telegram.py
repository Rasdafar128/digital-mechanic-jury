import io
import json
import os
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

import telegram_bot as bot


class TelegramWorkflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {"DATA_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)
        self.db = bot.state_db()
        self.addCleanup(self.db.close)
        self.send = Mock()
        self.ident = 0

    def send_text(self, text, chat=101, kind="private"):
        self.ident += 1
        update = {
            "update_id": self.ident,
            "message": {"chat": {"type": kind, "id": chat}, "text": text},
        }
        bot.process_update(self.db, update, self.send)
        return self.send.call_args.args[-1] if self.send.called else None

    def test_lifecycle(self):
        self.assertIn("ЯМЗ", self.send_text("/demo"))
        self.assertIn("мм", self.send_text("Какой должен быть зазор?"))
        self.assertIn("подтверждения", self.send_text("/export"))
        draft = self.send_text("/draft")
        ticket = re.search(r"DM-[A-F0-9]{10}", draft).group()
        self.assertIn("Качество записи снижено", draft)
        for code in ("low", "medium", "high"):
            self.assertIn(bot.PRIORITIES[code], draft)
        self.assertEqual(self.send_text(f"/confirm {ticket}", chat=202), bot.NO_CASE)
        self.assertIn("актуальный", self.send_text("/confirm DM-0000000000"))
        self.assertIn("предупреждение", self.send_text(f"/confirm {ticket} low"))
        self.assertRegex(self.send_text(f"/confirm {ticket} low согласен"), r"подтверждена.*TKT-\d+")
        exported = self.send_text("/export")["ticket"]
        self.assertEqual(exported["status"], "confirmed")
        self.assertEqual(exported["toir_payload"]["urgency"], "low")
        self.assertTrue(exported["warning_acknowledged"])

    def test_confirm_retries_saved_ticket_after_connection_refusal(self):
        import neuro_api
        self.send_text("/demo")
        ticket = re.search(r"DM-[A-F0-9]{10}", self.send_text("/draft")).group()
        with patch("neuro_api.submit", side_effect=[neuro_api.TicketNotSent(502, "offline"),
                                                    {"status": "created", "ticket_id": "TKT-1234"}]) as send:
            notice = self.send_text(f"/confirm {ticket} low согласен")
            self.assertIn("Заявка сохранена", notice)
            self.assertIn(f"/confirm {ticket}", notice)
            self.assertIn("TKT-1234", self.send_text(f"/confirm {ticket}"))
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])

    def test_mismatched_ml_stops_before_ticket(self):
        response = self.send_text("/check Y652CK98 S-0132")
        self.assertIn("Расхождение данных", response)
        self.assertNotIn("/draft", response)
        self.assertIn("Уточните результат", self.send_text("/draft"))

    def test_fleet_select_and_failed_check(self):
        self.assertIn("P456AT178", self.send_text("/fleet"))
        self.assertIn("стр. 2", self.send_text("/fleet 2"))
        self.assertIn("S-0003", self.send_text("/check P456AT178"))
        self.assertIn("Повторите запись", self.send_text("/check P456AT178 S-0003"))
        self.assertIn("отклонени", self.send_text("/draft"))
        self.assertIn("НОМЕР_ТС", self.send_text("/check"))

    def test_skip_group(self):
        self.send_text("/demo", kind="group")
        self.send.assert_not_called()

    def test_recover_delivery_without_duplicate_case(self):
        update = {
            "update_id": 1,
            "message": {"chat": {"type": "private", "id": 101}, "text": "/demo"},
        }
        self.send.side_effect = ConnectionError()
        with self.assertRaises(ConnectionError):
            bot.process_update(self.db, update, self.send)
        first = self.db.execute("SELECT active FROM sessions").fetchone()
        self.send.side_effect = None
        bot.process_update(self.db, update, self.send)
        self.assertEqual(
            first, self.db.execute("SELECT active FROM sessions").fetchone()
        )
        bot.process_update(self.db, update, self.send)
        self.assertEqual(self.send.call_count, 2)

    def test_import_text_and_export(self):
        record = {
            "report_id": "SMS-42",
            "engine_model": "ЯМЗ-536",
            "readings": [{"label": "стук клапанного механизма", "status": "anomaly"}],
        }
        self.assertIn(
            "Разбор отчёта", self.send_text(json.dumps(record, ensure_ascii=False))
        )
        self.assertIn("мм", self.send_text("Какой должен быть зазор?"))
        number = re.search(r"DM-[A-F0-9]{10}", self.send_text("/draft")).group()
        self.assertIn("подтверждена", self.send_text("/confirm " + number))
        self.assertEqual(
            self.send_text("/export")["ticket"]["body"]["source_report_id"], "SMS-42"
        )
        self.assertIn("непустым", self.send_text("[]"))
        self.assertIn("синтаксис", self.send_text("{err"))
        self.assertIn("SMS-42", str(self.send_text("/export")))
        self.send_text(json.dumps(dict(record, report_id="SMS-43")))
        self.assertIn("подтверждения", self.send_text("/export"))

    def test_json_file_path(self):
        client = bot.Telegram("123:mock")
        b = '{"report_id":"FILE-1","engine_model":"ЯМЗ-536"}'.encode("utf-8-sig")
        update = {
            "update_id": 1,
            "message": {
                "chat": {"type": "private", "id": 404},
                "document": {
                    "file_id": "abc",
                    "file_name": "Отчёт.JSON",
                    "file_size": len(b),
                },
            },
        }
        with (
            patch.object(
                client, "call", return_value={"file_path": "documents/file_1.json"}
            ) as api,
            patch.object(bot.request, "urlopen", return_value=io.BytesIO(b)) as fetch,
        ):
            bot.process_update(self.db, update, self.send, client.download)
        api.assert_called_once_with("getFile", {"file_id": "abc"})
        fetch.assert_called_once_with(
            client.file_base + "documents/file_1.json", timeout=30
        )
        self.assertIn("Разбор отчёта · ЯМЗ-536", self.send.call_args.args[1])

    def test_reject_large_file_and_private_chat_only(self):
        download = Mock()
        msg = {
            "chat": {"type": "private", "id": 404},
            "document": {
                "file_id": "a",
                "file_name": "file.json",
                "file_size": bot.server.MAX_BYTES + 1,
            },
        }
        bot.process_update(
            self.db, {"update_id": 1, "message": msg}, self.send, download
        )
        self.assertIn("1 МБ", self.send.call_args.args[1])
        download.assert_not_called()
        msg["chat"]["type"] = "group"
        msg["document"]["file_size"] = 10
        bot.process_update(
            self.db, {"update_id": 2, "message": msg}, self.send, download
        )
        download.assert_not_called()

    def test_download_checks_actual_size(self):
        client = bot.Telegram("123:mock")
        with (
            patch.object(
                client, "call", return_value={"file_path": "documents/f.json"}
            ),
            patch.object(
                bot.request,
                "urlopen",
                return_value=io.BytesIO(b"a" * (bot.server.MAX_BYTES + 1)),
            ),
        ):
            with self.assertRaisesRegex(bot.ServiceError, "1 МБ"):
                client.download("any")
