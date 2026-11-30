# meta developer: @your_username

from telethon.tl.types import Message
from .. import loader, utils


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "—"
    sec = int(round(seconds))
    if sec < 60:
        return f"{sec}с"
    mins = sec // 60
    if mins < 60:
        return f"{mins}м {sec % 60}с"
    hours = mins // 60
    if hours < 24:
        return f"{hours}ч {mins % 60}м"
    days = hours // 24
    return f"{days}д {hours % 24}ч"


@loader.tds
class ChatStatsMod(loader.Module):
    """Анализ общения, инициативы и времени ответа в диалоге"""

    strings = {
        "name": "ChatStats",
        "cfg_gap": "Пауза в секундах для засчёта новой инициативы (по умолчанию 3600 = 1 час)",
        "cfg_limit": "Сколько последних сообщений просканировать при анализе истории (0 = весь чат)",
        "scanning": "Сканирую историю чата, подожди минутку...",
        "no_data": "В чате вообще нет текстовых сообщений, балбес.",
        "report": (
            "<b>Разбор общения</b> <i>(проанализировано: <code>{}</code> сообщ.)</i>\n\n"
            "<b>Ты:</b> <code>{}</code> сообщ. (ср. длина: <code>{}</code> симв.)\n"
            "• Инициатив: <code>{}</code> (<code>{}%</code>)\n"
            "• Ср. время ответа: <code>{}</code> (посл.: <code>{}</code>)\n\n"
            "<b>Собеседник:</b> <code>{}</code> сообщ. (ср. длина: <code>{}</code> симв.)\n"
            "• Инициатив: <code>{}</code> (<code>{}%</code>)\n"
            "• Ср. время ответа: <code>{}</code> (посл.: <code>{}</code>)\n\n"
            "<b>Вердикт:</b> {}"
        ),
        "reset_done": "Локальная статистика по этому чату сброшена.",
    }

    def __init__(self):
        self.config = loader.ModuleConfig(
            loader.ConfigValue(
                "init_gap",
                3600,
                lambda: self.strings("cfg_gap"),
                validator=loader.validators.Integer(minimum=60, maximum=86400),
            ),
            loader.ConfigValue(
                "history_limit",
                2000,
                lambda: self.strings("cfg_limit"),
                validator=loader.validators.Integer(minimum=0, maximum=100000),
            ),
        )

    async def client_ready(self, client, db):
        self.client = client
        self.db = db
        self._me = await client.get_me()

    def _empty_stats(self) -> dict:
        return {
            "scanned": 0,
            "me": {"count": 0, "chars": 0, "init": 0, "resp_sum": 0.0, "resp_cnt": 0, "last_resp": None},
            "other": {"count": 0, "chars": 0, "init": 0, "resp_sum": 0.0, "resp_cnt": 0, "last_resp": None},
        }

    @staticmethod
    def _verdict(
        me_init: int,
        other_init: int,
        me_cnt: int,
        other_cnt: int,
        me_avg_r: float | None,
        other_avg_r: float | None,
    ) -> str:
        total_init = me_init + other_init
        if total_init == 0:
            return "Равная тишина, оба молчите в тряпочку."
        me_share = me_init / total_init
        if me_share > 0.65:
            base = "Ты тащишь диалог на себе и чаще всех дёргаешь первым."
        elif me_share < 0.35:
            base = "Собеседник чаще проявляет инициативу, а ты на подхвате."
        elif me_cnt > other_cnt * 1.5:
            base = "Инициатива примерно поровну, но сообщений от тебя заметно больше."
        elif other_cnt > me_cnt * 1.5:
            base = "Инициатива примерно поровну, но собеседник строчит чаще."
        else:
            base = "Паритет: оба нормально вкладываетесь и начинаете разговоры."

        if me_avg_r is not None and other_avg_r is not None:
            if other_avg_r > me_avg_r * 2.5:
                base += " По скорости ты летаешь, а собеседник любит пораздуплять."
            elif me_avg_r > other_avg_r * 2.5:
                base += " Собеседник отвечает шустро, а ты вечно пропадаешь."
        return base

    async def _collect_history(self, chat_id: int) -> dict:
        stats = self._empty_stats()
        gap = self.config["init_gap"]
        limit = self.config["history_limit"]
        iter_limit = None if limit == 0 else limit

        msgs = []
        async for msg in self.client.iter_messages(chat_id, limit=iter_limit):
            if not isinstance(msg, Message) or not msg.text or msg.text.startswith("."):
                continue
            if not msg.date:
                continue
            msgs.append(msg)

        msgs.reverse()

        last_ts = None
        last_role = None

        for msg in msgs:
            ts = msg.date.timestamp()
            role = "me" if msg.out or msg.sender_id == self._me.id else "other"

            is_new_init = last_ts is None or (ts - last_ts) >= gap
            if not is_new_init and last_role is not None and last_role != role and last_ts is not None:
                delta = ts - last_ts
                if delta >= 0:
                    stats[role]["resp_sum"] += delta
                    stats[role]["resp_cnt"] += 1
                    stats[role]["last_resp"] = delta

            stats[role]["count"] += 1
            stats[role]["chars"] += len(msg.text)
            stats["scanned"] += 1
            if is_new_init:
                stats[role]["init"] += 1

            last_ts = ts
            last_role = role

        return stats

    @loader.command()
    async def cstats(self, message: Message):
        """Просканировать чат с начала (или по лимиту) и выдать анализ"""
        chat_id = utils.get_chat_id(message)
        status_msg = await utils.answer(message, self.strings("scanning"))

        data = await self._collect_history(chat_id)
        me = data["me"]
        other = data["other"]

        if me["count"] + other["count"] == 0:
            await utils.answer(status_msg, self.strings("no_data"))
            return

        total_init = me["init"] + other["init"]
        me_init_pct = round((me["init"] / total_init) * 100) if total_init else 0
        other_init_pct = round((other["init"] / total_init) * 100) if total_init else 0

        me_avg = round(me["chars"] / me["count"]) if me["count"] else 0
        other_avg = round(other["chars"] / other["count"]) if other["count"] else 0

        me_avg_r = (me["resp_sum"] / me["resp_cnt"]) if me["resp_cnt"] else None
        other_avg_r = (other["resp_sum"] / other["resp_cnt"]) if other["resp_cnt"] else None

        text = self.strings("report").format(
            data["scanned"],
            me["count"],
            me_avg,
            me["init"],
            me_init_pct,
            _fmt_duration(me_avg_r),
            _fmt_duration(me.get("last_resp")),
            other["count"],
            other_avg,
            other["init"],
            other_init_pct,
            _fmt_duration(other_avg_r),
            _fmt_duration(other.get("last_resp")),
            self._verdict(me["init"], other["init"], me["count"], other["count"], me_avg_r, other_avg_r),
        )
        await utils.answer(status_msg, text)

    @loader.command()
    async def cstatsreset(self, message: Message):
        """Очистить сохранённые метки (если остались со старой версии)"""
        chat_id = utils.get_chat_id(message)
        all_data = self.db.get(self.strings("name"), "chats", {})
        all_data.pop(str(chat_id), None)
        self.db.set(self.strings("name"), "chats", all_data)
        await utils.answer(message, self.strings("reset_done"))
