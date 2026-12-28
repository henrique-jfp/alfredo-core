"""
Testes unitários para o Motor de Rotinas v2:
- Calendário de feriados BR + RJ (fixos e móveis)
- Janela de repetição nativa (repeat_interval_minutes + repeat_until)
- Cancelamento só por hoje (skipped_date + skip_today)
- Ignorar feriados (skip_holidays)
"""
import unittest
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from core.services.holidays_br import is_holiday_br
from core.services.scheduler import SchedulerManager

TZ = ZoneInfo("America/Sao_Paulo")


class TestHolidaysBR(unittest.TestCase):
    def test_fixed_and_movable_holidays_2026(self):
        self.assertEqual(is_holiday_br(date(2026, 1, 1))[0], True)   # Ano Novo
        self.assertEqual(is_holiday_br(date(2026, 1, 20))[0], True)  # São Sebastião RJ
        self.assertEqual(is_holiday_br(date(2026, 2, 17))[0], True)  # Carnaval Terça 2026
        self.assertEqual(is_holiday_br(date(2026, 4, 3))[0], True)   # Sexta-Feira Santa 2026
        self.assertEqual(is_holiday_br(date(2026, 4, 23))[0], True)  # São Jorge RJ
        self.assertEqual(is_holiday_br(date(2026, 6, 4))[0], True)   # Corpus Christi 2026
        self.assertEqual(is_holiday_br(date(2026, 12, 25))[0], True) # Natal
        self.assertEqual(is_holiday_br(date(2026, 12, 28)), (False, None))  # Segunda comum


class TestRoutineScheduling(unittest.TestCase):
    def _make_routine(self, **overrides):
        base = dict(
            name="Lanche da Laura",
            trigger_type="time",
            trigger_value="07:00",
            days_of_week="1,2,3,4,5",
            is_active=True,
            repeat_interval_minutes=2,
            repeat_until="07:12",
            skip_holidays=True,
            skipped_date=None,
            last_run=None,
        )
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_repeat_window_and_skip_today(self):
        rt = self._make_routine()
        # Segunda-feira 28/12/2026 (dia útil normal)
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 0, tzinfo=TZ)))
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 1, tzinfo=TZ)))
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 2, tzinfo=TZ)))
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 12, tzinfo=TZ)))
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 14, tzinfo=TZ)))

        # Mesmo minuto já disparado não repete no mesmo minuto
        rt.last_run = datetime(2026, 12, 28, 7, 2)
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 2, tzinfo=TZ)))
        # Próximo intervalo (07:04) dispara normalmente
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 4, tzinfo=TZ)))

        # Pulada hoje -> para imediatamente 07:04..07:12 e volta amanhã (29/12) às 07:00
        rt.skipped_date = "2026-12-28"
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 4, tzinfo=TZ)))
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 29, 7, 0, tzinfo=TZ)))

    def test_skip_holidays_on_christmas(self):
        rt = self._make_routine()
        # Sexta-feira 25/12/2026 (Natal) -> não dispara quando skip_holidays=True
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 25, 7, 0, tzinfo=TZ)))
        rt.skip_holidays = False
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 25, 7, 0, tzinfo=TZ)))

    def test_single_fire_without_repeat(self):
        rt = self._make_routine(repeat_interval_minutes=None, repeat_until=None)
        self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 0, tzinfo=TZ)))
        rt.last_run = datetime(2026, 12, 28, 7, 0)
        self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, 7, 0, tzinfo=TZ)))

    def test_every_3_hours_baby_routine(self):
        rt = self._make_routine(
            name="Rotina do Têtê",
            trigger_value="00:00",
            days_of_week="0,1,2,3,4,5,6",
            repeat_interval_minutes=180,
            repeat_until="23:59",
            skip_holidays=False,
        )
        for h in (0, 3, 6, 9, 12, 15, 18, 21):
            self.assertTrue(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, h, 0, tzinfo=TZ)), f"Falhou em {h:02d}:00")
        for h in (1, 2, 4, 5, 7, 10, 22, 23):
            self.assertFalse(SchedulerManager.should_routine_fire(rt, datetime(2026, 12, 28, h, 0, tzinfo=TZ)), f"Disparou indevido em {h:02d}:00")


if __name__ == "__main__":
    unittest.main()
