import unittest
from core.brain.routers.find_phone import parse_find_phone
from core.brain.semantic_router import FastSemanticRouter


class TestFindPhoneRouter(unittest.TestCase):
    def test_matches_person_names(self):
        self.assertEqual(parse_find_phone("achar celular do Henrique"), [{"person": "Henrique"}])
        self.assertEqual(parse_find_phone("cadê o celular da Natasha?"), [{"person": "Natasha"}])
        self.assertEqual(parse_find_phone("faz o celular da Nat tocar"), [{"person": "Nat"}])
        self.assertEqual(parse_find_phone("onde está o meu celular"), [{"person": "meu"}])
        self.assertEqual(parse_find_phone("procurar o iphone da natasha"), [{"person": "natasha"}])

    def test_fast_semantic_router_end_to_end(self):
        sr = FastSemanticRouter()
        res = sr.match("alexa acha o celular do henrique")
        self.assertIsNotNone(res)
        tool, args, _ = res
        self.assertEqual(tool, "find_phone")
        self.assertEqual(args, {"person": "henrique"})

    def test_ignores_unrelated_phrases(self):
        self.assertIsNone(parse_find_phone("carrega o celular"))
        self.assertIsNone(parse_find_phone("liga a luz da sala"))
        self.assertIsNone(parse_find_phone("cria um timer de 10 segundos"))


if __name__ == "__main__":
    unittest.main()
