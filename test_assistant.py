"""Garde-fous de l'assistant : rien d'inventé, rien de renvoyé deux fois. Sans appel à une IA."""
import json
import unittest

import assistant as ai
from engine import Line

LINES = [Line("Participants", 60, 68, "Le budget est de 40 000 euros."),
         Line("Moi", 90, 99, "Paul enverra la maquette vendredi."),
         Line("Participants", 200, 209, "Le budget est de 60 000 euros, tu confirmes ?")]


def reply(*items):
    return json.dumps({"memoire": "Budget annoncé.", "suggestions": list(items)}, ensure_ascii=False)


class Suggestions(unittest.TestCase):
    def test_question_for_me(self):
        item = {"type": "réponse", "a_propos": "Tu confirmes ?", "pour_moi": True, "texte": "Je vérifie et je te confirme."}
        result = ai.parse_reply(reply(item), [], LINES)
        self.assertEqual(result.suggestions, (ai.Suggestion("Question posée", item["texte"], "Tu confirmes ?", True),))
        self.assertEqual(ai.parse_reply(reply({**item, "texte": "Une réponse toute différente."}),
                                        list(result.suggestions), LINES).suggestions, ())

    def test_contradiction_needs_two_real_passages(self):
        item = {"type": "contradiction", "texte": "Quel budget retient-on ?"}
        for about, count in (("40 000 [00:01:00] puis 60 000 [00:03:20]", 1), ("40 000 [00:01:00] puis 60 000 [00:09:59]", 0),
                             ("40 000 puis 60 000", 0)):
            with self.subTest(about=about):
                self.assertEqual(len(ai.parse_reply(reply({**item, "a_propos": about}), [], LINES).suggestions), count)

    def test_unusable_replies(self):
        for text in ("Bonjour", "[]", '{"suggestions": 3}'):
            with self.subTest(text=text), self.assertRaises(ai.SuggestionError):
                ai.parse_reply(text, [], LINES)
        self.assertEqual(ai.parse_reply(reply(None, {"type": 3}, {"type": "idée"}), [], LINES).suggestions, ())

    def test_questions_detected_locally(self):
        for text in ("Tu confirmes ?", "Est-ce que c'est prêt", "Pouvez-vous nous en dire plus", "Combien ça coûte"):
            self.assertTrue(ai.is_question(text), text)
        self.assertFalse(ai.is_question("La maquette est prête."))


class Grounding(unittest.TestCase):
    def test_report_drops_what_no_passage_supports(self):
        text = ai.parse_report(json.dumps({
            "decisions": [{"texte": "Recruter dix personnes", "temps": "00:59:00"}],
            "actions": [{"texte": "Envoyer la maquette", "responsable": "Paul", "echeance": "vendredi", "temps": "[00:01:30]"},
                        {"texte": "Valider le budget", "responsable": "Sophie", "echeance": "12 mars", "temps": "00:03:20"}]}),
            LINES, "")
        self.assertNotIn("Recruter", text)
        self.assertIn("Éléments écartés, faute de passage source : 1", text)
        self.assertIn("Envoyer la maquette\n   Responsable : Paul · Échéance : vendredi [00:01:30]", text)
        self.assertIn("Valider le budget\n   Responsable : non précisé · Échéance : non précisé [00:03:20]", text)

    def test_unknown_timecodes_are_flagged(self):
        self.assertEqual(ai.clean("## **Budget**\n- 40 000 [00:01:00]\n- 9 [00:07:07]", LINES),
                         "Budget\n• 40 000 [00:01:00]\n• 9 [passage introuvable]")

    def test_only_pages_found_by_the_search_count(self):
        answer = json.dumps({"verdict": "confirmé", "explication": "Oui.", "sources": [
            {"titre": "Vraie", "url": "https://a.fr/x"}, {"titre": "Inventée", "url": "https://b.fr/y"}]})
        for name, events in (
                ("claude", [{"type": "assistant", "message": {"content": [
                                {"type": "tool_use", "name": "WebSearch", "id": "search1"}]}},
                            {"type": "user", "message": {"content": [
                                {"type": "text", "text": 'Links: [{"url":"https://b.fr/y"}]'},
                                {"type": "tool_result", "tool_use_id": "search1",
                                 "content": 'Links: [{"title":"T","url":"https://a.fr/x"}]'}]}},
                            {"type": "result", "result": answer}]),
                ("codex", [{"type": "item.completed", "item": {"type": "web_search", "results": [{"url": "https://a.fr/x"}]}},
                           {"type": "item.completed", "item": {"type": "agent_message", "text": answer}}])):
            with self.subTest(client=name):
                final, envelope, found = ai._read_events("\n".join(map(json.dumps, events)))
                checked = ai.parse_check(final or json.loads(envelope)["result"], found)
                self.assertEqual(checked, "Confirmé. Oui.\nVraie\nhttps://a.fr/x")
        self.assertTrue(ai.parse_check(answer, set()).startswith("Non vérifié"))

    def test_local_model_cannot_verify(self):
        with self.assertRaises(ai.SuggestionError):
            ai.verify(ai.OLLAMA, "x", "Un fait", None)

    def test_transcript_keeps_the_end_and_says_so(self):
        self.assertEqual(ai.transcript(LINES, 10_000)[1], None)
        text, since = ai.transcript(LINES, 130)
        self.assertEqual(since, 90)
        self.assertTrue(text.startswith("[00:01:30] Moi : Paul"))


if __name__ == "__main__":
    unittest.main()
