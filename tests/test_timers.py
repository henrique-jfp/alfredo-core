import unittest
from core.brain.routers.timer import parse_timers
from core.brain.skills.timer_skill import format_duration_pt


class TestTimerRouter(unittest.TestCase):
    def test_no_false_positives_on_normal_sentences(self):
        phrases = [
            "a série tem 50 minutos",
            "eu dormi 6 horas hoje",
            "quanto tempo falta, 10 minutos?",
            "demora 20 minutos para chegar",
            "o filme dura 2 horas",
            "fiquei 15 minutos esperando",
            "que horas são agora?",
        ]
        for p in phrases:
            self.assertIsNone(parse_timers(p), f"Falso positivo para: {p}")

    def test_compound_durations(self):
        res = parse_timers("cria um timer de 1 hora e meia para o bolo")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["duration"], 5400)
        self.assertEqual(res[0]["label"], "o bolo")

        res2 = parse_timers("coloca um timer de meia hora")
        self.assertEqual(res2[0]["duration"], 1800)

        res3 = parse_timers("marca 1h30 para o assado")
        self.assertEqual(res3[0]["duration"], 5400)

        res4 = parse_timers("Me avise em 2h30 que preciso dar o peito")
        self.assertEqual(res4[0]["duration"], 9000)
        self.assertEqual(res4[0]["label"], "preciso dar o peito")

    def test_multiple_timers_and_whatsapp_flag(self):
        res = parse_timers("me avisa em 5 minutos para o ovo e 10 minutos para o arroz no whatsapp")
        self.assertIsNotNone(res)
        self.assertEqual(len(res), 2)
        self.assertEqual(res[0]["duration"], 300)
        self.assertEqual(res[0]["label"], "o ovo")
        self.assertEqual(res[1]["duration"], 600)
        self.assertEqual(res[1]["label"], "o arroz")
        self.assertTrue(res[0].get("notify_whatsapp"))
        self.assertTrue(res[1].get("notify_whatsapp"))
        self.assertTrue(res[0].get("call_whatsapp"))

        res_call = parse_timers("cria um timer de 5 minutos e me liga no celular")
        self.assertIsNotNone(res_call)
        self.assertTrue(res_call[0].get("notify_whatsapp"))
        self.assertTrue(res_call[0].get("call_whatsapp"))

    def test_cancel_and_snooze(self):
        c1 = parse_timers("cancela o timer do ovo")
        self.assertEqual(c1[0]["action"], "delete")
        self.assertFalse(c1[0]["cancel_all"])
        self.assertEqual(c1[0]["label"], "ovo")

        c2 = parse_timers("cancela todos os alarmes")
        self.assertEqual(c2[0]["action"], "delete")
        self.assertTrue(c2[0]["cancel_all"])

        s1 = parse_timers("soneca")
        self.assertEqual(s1[0]["action"], "snooze")
        self.assertEqual(s1[0]["duration"], 300)

        s2 = parse_timers("mais 10 minutos")
        self.assertEqual(s2[0]["action"], "snooze")
        self.assertEqual(s2[0]["duration"], 600)

    def test_absolute_alarm_defers_to_skill(self):
        self.assertIsNone(parse_timers("alarme para as 7 horas"))
        self.assertIsNone(parse_timers("me acorde às 7h30"))
        # Frase conversacional com "de novo" deve ir para a IA extrair o contexto real
        self.assertIsNone(parse_timers("acabei de botar o matheus para mamar, me lembre de novo em 3 horas"))

    def test_format_duration_pt(self):
        self.assertEqual(format_duration_pt(45), "45 segundos")
        self.assertEqual(format_duration_pt(300), "5 minutos")
        self.assertEqual(format_duration_pt(5400), "1 hora e 30 minutos")
        self.assertEqual(format_duration_pt(90), "1 minuto e 30 segundos")


if __name__ == "__main__":
    unittest.main()
