import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.brain.routers.recipe import _parse_recipe_nav
from core.brain.skills.recipe_skill import RecipeSkill


_SAMPLE_RECIPE = {
    "title": "Macarrão à Carbonara",
    "ingredients": ["300g de espaguete", "150g de guanciale", "3 gemas", "80g de pecorino"],
    "steps": [
        "Cozinhe o espaguete em água fervente com sal.",
        "Doure o guanciale na frigideira até ficar crocante.",
        "Misture as gemas com o queijo e junte ao macarrão fora do fogo.",
    ],
}


class TestRecipeSkill(unittest.TestCase):
    def setUp(self):
        self.skill = RecipeSkill()

    @patch("core.brain.skills.recipe_skill._generate_structured_recipe", return_value=_SAMPLE_RECIPE)
    def test_voice_recipe_and_navigation(self, _mock_gen):
        ctx = {"source": "satellite", "room_id": "ROOM_LIVING"}
        res = self.skill.execute_tool({"action": "recipe", "query": "carbonara"}, ctx)
        self.assertEqual(res["status"], "success")
        self.assertIn("Passo 1 de 3", res["direct_response"])
        self.assertIn("300g de espaguete", res["direct_response"])
        saved_params = res["session"]["params"]
        self.assertEqual(saved_params["step"], 1)
        self.assertEqual(len(saved_params["steps"]), 3)

        fake_session = SimpleNamespace(state_data=json.dumps(saved_params))
        with patch("core.brain.skills.recipe_skill._load_recipe_from_session", return_value=json.loads(fake_session.state_data)):
            res2 = self.skill.execute_tool({"action": "next_step"}, ctx)
            self.assertIn("Passo 2 de 3", res2["direct_response"])
            self.assertEqual(res2["session"]["params"]["step"], 2)

            res_ing = self.skill.execute_tool({"action": "ingredients"}, ctx)
            self.assertIn("150g de guanciale", res_ing["direct_response"])

        last_params = dict(saved_params, step=3)
        with patch("core.brain.skills.recipe_skill._load_recipe_from_session", return_value=last_params):
            res_end = self.skill.execute_tool({"action": "next_step"}, ctx)
            self.assertTrue(res_end["session"]["end"])

    @patch("core.brain.skills.recipe_skill._generate_structured_recipe", return_value=_SAMPLE_RECIPE)
    def test_whatsapp_text_splits_ingredients_and_steps(self, _mock_gen):
        ctx = {"source": "whatsapp", "wants_audio": False, "extra_wa_messages": []}
        res = self.skill.execute_tool({"action": "recipe", "query": "carbonara"}, ctx)
        self.assertEqual(len(ctx["extra_wa_messages"]), 1)
        self.assertIn("Ingredientes:", ctx["extra_wa_messages"][0])
        self.assertIn("Modo de preparo (3 passos):", res["direct_response"])
        self.assertIn("1. Cozinhe o espaguete", res["direct_response"])

    @patch("core.brain.skills.recipe_skill._generate_structured_recipe", return_value=_SAMPLE_RECIPE)
    def test_whatsapp_audio_sends_both_texts_and_spoken_steps(self, _mock_gen):
        ctx = {"source": "whatsapp", "wants_audio": True, "extra_wa_messages": []}
        res = self.skill.execute_tool({"action": "recipe", "query": "carbonara"}, ctx)
        self.assertEqual(len(ctx["extra_wa_messages"]), 2)
        self.assertIn("Ingredientes:", ctx["extra_wa_messages"][0])
        self.assertIn("Modo de preparo (3 passos):", ctx["extra_wa_messages"][1])
        self.assertIn("Primeiro passo:", res["direct_response"])
        self.assertIn("Por último, passo final:", res["direct_response"])

    def test_recipe_nav_parser(self):
        self.assertEqual(_parse_recipe_nav("alexa proximo passo"), [{"action": "next_step", "query": ""}])
        self.assertEqual(_parse_recipe_nav("volta um passo"), [{"action": "prev_step", "query": ""}])
        self.assertEqual(_parse_recipe_nav("repete o passo"), [{"action": "repeat_step", "query": ""}])
        self.assertEqual(_parse_recipe_nav("quais os ingredientes"), [{"action": "ingredients", "query": ""}])
        self.assertEqual(_parse_recipe_nav("terminei a receita"), [{"action": "finish", "query": ""}])
        self.assertIsNone(_parse_recipe_nav("liga a luz da sala"))


if __name__ == "__main__":
    unittest.main()
