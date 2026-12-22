"""Parcours complet dans la vraie fenêtre, avec audio et Handy simulés."""
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import assistant as ai
import history
import updater
from documents import Document
from engine import Device, HandyEngine, Line
from test_engine import FAKE_CLI, signal


class Stream:
    def __init__(self, callback, rate, channels):
        self.callback, self.rate, self.channels, self.active = callback, rate, channels, False

    def start_stream(self):
        self.active = True
        threading.Thread(target=self.feed, daemon=True).start()

    def feed(self):
        # Mono microphone speaks, stereo loopback stays silent.
        data = signal(self.rate, .02, 1) if self.channels == 1 else bytes(self.rate // 50 * 4)
        while self.active:
            self.callback(data, 0, {}, 0)
            time.sleep(.02)

    def is_active(self):
        return self.active

    def stop_stream(self):
        self.active = False

    def close(self):
        pass


class Audio:
    def open(self, **kw):
        return Stream(kw["stream_callback"], kw["rate"], kw["channels"])

    def terminate(self):
        pass


@unittest.skipUnless(sys.platform == "win32", "Interface Windows")
class MeetingFlow(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.handy = self.folder / "Handy.exe"
        stub = self.folder / "stub.py"
        stub.write_text(FAKE_CLI, encoding="utf-8")
        microphones = [Device(1, "Micro", 48000, 1, "Moi"), Device(3, "Micro", 48000, 1, "Moi"),
                       Device(4, "Casque", 48000, 1, "Moi")]
        speakers = [Device(2, "Casque [Loopback]", 48000, 2, "Participants")]
        self.errors = []
        self.release = None
        for target, name, value in (
                (app, "SETTINGS", self.folder / "reglages" / "reglages.json"),
                (app, "find_handy", lambda: str(self.handy) if self.handy.is_file() else ""),
                (app, "enumerate_devices", lambda: (microphones, speakers, 1, 2)),
                (app, "HandyEngine", lambda path, model="": HandyEngine(
                    "", model, command=[sys.executable, str(stub)])),
                (updater, "check", lambda is_idle: self.release),
                (updater, "fetch", lambda release, is_idle: None),
                (history, "FOLDER", self.folder / "reunions"),
                (tk.Tk, "report_callback_exception", lambda *error: self.errors.append(error))):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        modules = patch.dict(sys.modules, {"pyaudiowpatch": SimpleNamespace(PyAudio=Audio, paInt16=8, paContinue=0),
                                          "voices": SimpleNamespace(Voices=lambda: None)})
        modules.start()
        self.addCleanup(modules.stop)

    def open(self):
        window = app.Releve(tk.Tk())
        self.addCleanup(lambda: self.shut(window))
        self.wait(window, lambda: window.microphones and not window.model_loading)
        return window

    def shut(self, window):
        try:
            window.root.destroy()
        except tk.TclError:
            pass

    def wait(self, window, condition):
        limit = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), limit, "délai dépassé")
            window.root.update()
            time.sleep(.01)

    def test_first_run_meeting_and_restart(self):
        window = self.open()
        self.assertEqual(window.record["state"], "disabled")
        self.assertTrue(window.download.winfo_manager())
        self.handy.touch()
        window.reload.invoke()
        self.wait(window, lambda: window.models)
        self.assertFalse(window.download.winfo_manager())
        self.assertEqual(list(window.microphones), [app.NO_SOURCE, "Micro (1)", "Micro (3)", "Casque"])

        window.mic.set("Casque")
        self.assertEqual(window.record["state"], "disabled")
        window.check.invoke()
        window.record.invoke()
        self.wait(window, lambda: window.phase == "recording" and "Moi" in window.heard)
        self.assertEqual(window.trace.itemcget("mute-Participants", "state"), "normal")
        self.assertEqual(window.trace.itemcget("mute-Moi", "state"), "hidden")
        self.assertFalse(window.setup.winfo_manager())

        window.mini_button.invoke()  # The floating window shows the same transcript.
        self.wait(window, lambda: window.root.state() == "iconic")
        window.stop.invoke()
        self.wait(window, lambda: window.phase == "idle" and window.saved)
        self.assertIn("Bonjour, test de réunion.", window.mini_views[0].get("1.0", "end"))
        window.toggle_mini()
        self.wait(window, lambda: window.mini is None)
        self.assertIn("Bonjour, test de réunion.", window.text.get("1.0", "end"))
        self.assertEqual([m.lines for _, m in history.everything()], [window.lines])
        self.assertEqual(window.export["state"], "normal")
        self.assertTrue(window.setup.winfo_manager())
        self.assertFalse(window.consent.get())
        self.shut(window)

        window = self.open()
        self.assertEqual((window.mic.get(), window.speaker.get(), window.model.get()), ("Casque", "Casque", "Small"))
        self.assertEqual(self.errors, [])

    def test_update_button_retries_then_restarts(self):
        self.release = updater.Release("9.0.0", "", "")
        window = self.open()
        self.wait(window, lambda: window.update_bar.winfo_manager())
        self.assertIn("9.0.0", window.update_label["text"])
        with patch.object(updater, "install", side_effect=OSError("disque plein")):
            window.update_button.invoke()
            self.assertEqual(window.start_hint(), "Mise à jour en cours…")
            self.wait(window, lambda: not window.updating)
        self.assertEqual(window.notice_detail, "disque plein")
        self.assertFalse(window.restart)
        with patch.object(updater, "install") as install:
            window.update_button.invoke()
            limit = time.monotonic() + 5
            while not window.restart and time.monotonic() < limit:
                window.root.update()
        install.assert_called_once_with(self.release, restart=True)
        with self.assertRaises(tk.TclError):
            window.root.winfo_exists()
        self.assertEqual(self.errors, [])

    def test_ready_update_is_installed_on_close(self):
        self.release = updater.Release("9.0.0", "", "")
        window = self.open()
        self.wait(window, lambda: window.release)
        with patch.object(updater, "install") as install:
            window.close()
        install.assert_called_once_with(self.release)

    def dialog(self, window):
        window.root.update()
        return next(w for w in window.root.winfo_children() if isinstance(w, tk.Toplevel))

    def parts(self, widget, kind):
        found = [widget] if isinstance(widget, kind) else []
        return found + [part for child in widget.winfo_children() for part in self.parts(child, kind)]

    def press(self, dialog, text):
        next(b for b in self.parts(dialog, tk.Button) if b["text"] == text).invoke()

    def test_voices_autosave_and_history(self):
        window = self.open()
        window.meeting, window.meeting_path = history.Meeting("2026-12-20 09:00:00"), history.FOLDER / "a.releve"
        for start, source, text in ((10, "Moi", "On commence."), (20, "Voix 1", "Le budget est prêt."), (30, "Voix 2", "Très bien."),
                                    (40, "Voix 3", "D'accord.")):
            window.insert_line(Line(source, start, start + 8, text, 4.0))
        window.update_actions()
        self.assertEqual(window.voices_button["text"], "3 voix")
        window.assistant.report = "Responsable : Voix 1, pas Voix 12"
        window.voices_button.invoke()
        dialog = self.dialog(window)
        for field, name in zip(self.parts(dialog, app.ttk.Entry), ("Claire", "Voix 1", "Claire")):
            field.delete(0, "end")
            field.insert(0, name)
        self.press(dialog, "Appliquer")
        self.assertEqual([line.source for line in window.lines], ["Moi", "Claire", "Voix 1", "Claire"])
        self.assertEqual(window.assistant.report, "Responsable : Claire, pas Voix 12")
        window.insert_line(Line("Voix 1", 50, 58, "Suite.", 4.0))  # Heard as before, shown with its name.
        self.assertEqual(window.lines[-1].source, "Claire")
        self.wait(window, lambda: window.saved)
        self.assertNotIn("budget".encode(), window.meeting_path.read_bytes())

        with patch.object(history, "save", side_effect=OSError("disque plein")), \
                patch.object(app.messagebox, "askyesno", return_value=False) as ask:
            window.saved = False
            window.close()
        ask.assert_called_once()  # Unsaved words: Relevé stays open.
        self.assertTrue(window.root.winfo_exists())
        window.autosave()
        self.shut(window)

        history.save(history.FOLDER / "b.releve", history.Meeting("2026-12-21 10:00:00", 60, [Line("Moi", 0, 5, "Autre sujet", 4.0)]))
        (history.FOLDER / "c.releve").write_bytes(b"illisible")
        window = self.open()
        window.open_history()
        dialog = self.dialog(window)
        table = self.parts(dialog, app.ttk.Treeview)[0]
        self.wait(window, lambda: len(table.get_children()) == 2)
        self.assertEqual(len(table.get_children()), 2)
        self.parts(dialog, app.ttk.Entry)[0].insert(0, "BUDGET")
        self.assertEqual([table.item(row, "values")[2] for row in table.get_children()], ["Claire : Le budget est prêt."])
        self.press(dialog, "Ouvrir")
        self.assertEqual(len(window.lines), 5)
        self.assertEqual(window.text.get("current.first", "current.last"), "budget")
        self.assertIn("20 %", window.legend["Moi"]["text"])
        window.open_history()
        dialog = self.dialog(window)
        table = self.parts(dialog, app.ttk.Treeview)[0]
        self.wait(window, lambda: len(table.get_children()) == 2)
        with patch.object(app.messagebox, "askyesno", return_value=True):
            self.press(dialog, "Supprimer")
        self.assertFalse((history.FOLDER / "b.releve").exists())
        self.assertEqual(len(window.lines), 5)
        self.assertEqual(self.errors, [])

    def test_meeting_context_survives_restart_and_stays_with_its_meeting(self):
        def enter_context(window, text):
            dialog = self.dialog(window)
            field = self.parts(dialog, tk.Text)[0]
            self.assertEqual(field.get("1.0", "end-1c"), "")
            field.insert("1.0", text)
            self.press(dialog, "Appliquer")

        self.handy.touch()
        window = self.open()
        window.assistant.configure()
        enter_context(window, "Projet Désillusion")
        first = window.meeting_path
        self.assertTrue(history.load(first).draft)
        self.assertNotIn("Désillusion", app.SETTINGS.read_text(encoding="utf-8"))
        window.close()

        window = self.open()
        self.assertEqual(window.assistant.context, "Projet Désillusion")
        self.assertEqual(window.meeting_path, first)
        self.wait(window, lambda: window.models)
        window.check.invoke()
        window.record.invoke()
        self.wait(window, lambda: window.phase == "recording")
        self.assertEqual(window.meeting_path, first)
        self.assertEqual(window.assistant.context, "Projet Désillusion")
        window.stop.invoke()
        self.wait(window, lambda: window.phase == "idle" and window.saved)
        self.assertFalse(history.load(first).draft)

        window.new_button.invoke()
        enter_context(window, "Autre projet")
        second = window.meeting_path
        self.assertNotEqual(first, second)
        window.close()

        window = self.open()
        self.assertEqual(window.assistant.context, "Autre projet")
        window.open_history()
        dialog = self.dialog(window)
        table = self.parts(dialog, app.ttk.Treeview)[0]
        self.wait(window, lambda: len(table.get_children()) == 2)
        self.parts(dialog, app.ttk.Entry)[0].insert(0, "desillusion")
        self.assertEqual(table.get_children(), (str(first),))
        self.press(dialog, "Ouvrir")
        self.assertEqual(window.assistant.context, "Projet Désillusion")
        self.assertEqual(history.load(second).context, "Autre projet")
        self.assertEqual(self.errors, [])

    def test_long_archive_marks_skip_embedded_newlines(self):
        window = self.open()
        lines = [Line("Voix 1", i * 5, i * 5 + 2, "Première ligne.\nDeuxième ligne.", 1.5)
                 for i in range(1200)]
        window.show_lines(lines)
        mark = window.text.index(window.line_marks[-1])
        self.assertTrue(window.text.get(mark, f"{mark} lineend").startswith("01:39:55"))
        window.insert_line(Line("Moi", 1, 2, "Passage arrivé en retard.", 1))
        mark = window.text.index(window.line_marks[2])
        self.assertTrue(window.text.get(mark, f"{mark} lineend").startswith("00:00:05"))

    def test_search_and_assistant(self):
        window = self.open()
        helper = window.assistant
        for start, source, text in ((60, "Participants", "Le budget est validé ?"), (90, "Moi", "Été comme hiver, le BUDGET reste fixe.")):
            window.insert_line(Line(source, start, start + 8, text, 4.0))
        window.open_search()
        window.query.set("budget")
        self.assertEqual(window.search_count["text"], "1 sur 2")
        window.find(1)
        self.assertEqual(window.text.get("current.first", "current.last"), "BUDGET")
        window.query.set("ete")
        self.assertEqual(window.text.get("current.first", "current.last"), "Été")
        window.close_search()

        calls = []

        def answer(provider, model, instructions, data, cancel):
            calls.append((instructions, data))
            if instructions == ai.SUGGEST:
                return ('{"memoire":"m","suggestions":[{"type":"réponse","a_propos":"Le budget est validé ?",'
                        '"pour_moi":true,"texte":"Oui, il reste fixe."}]}')
            if instructions == ai.REPORT:
                return '{"decisions":[{"texte":"Budget fixe","temps":"00:01:30"}],"actions":[]}'
            return "Le budget est fixe [00:01:30]."

        helper.provider = ai.CLAUDE
        helper.documents = [Document("devis.pdf", 9, ((3, "Le budget total est de 8000 euros."), (7, "Mentions légales.")))]
        window.toggle_assistant()
        with patch.object(ai, "ask", answer), patch.object(app.messagebox, "askokcancel", return_value=True) as consent:
            window.phase, helper.approved_provider = "recording", ai.CLAUDE
            window.session = SimpleNamespace(levels={})
            helper.auto.set(True)
            self.wait(window, lambda: helper.history)
            self.assertIn("On te demande", helper.text.get("1.0", "end"))
            self.assertEqual(helper.text.index("@0,0"), "1.0")
            self.wait(window, lambda: not helper.job)
            helper.last_request = float("-inf")
            helper.tick()
            self.assertIsNone(helper.job)  # Nothing new was said: no second request.

            window.phase, window.completed, helper.approved_provider = "idle", True, None
            window.update_actions()
            window.show_speaking_time()
            self.assertIn("50 %", window.legend["Moi"]["text"])
            self.wait(window, lambda: helper.report_button.winfo_manager())
            for _ in range(2):  # The second click shows the same result again.
                helper.report_button.invoke()
                self.wait(window, lambda: not helper.job)
            helper.entry.insert(0, "Quel budget ?")
            helper.discuss()
            self.wait(window, lambda: not helper.job)
        self.assertEqual([call[0] for call in calls], [ai.SUGGEST, ai.REPORT, ai.DISCUSS])
        self.assertIn("Quel budget ?", calls[-1][1])
        self.assertIn("[devis.pdf, p. 3] Le budget total", calls[-1][1])
        self.assertNotIn("Mentions légales", calls[-1][1])
        self.assertIn("Budget fixe", helper.report)
        self.assertEqual(helper.entry.get(), "")
        consent.assert_called_once()
        window.show_passage("00:01:30")
        self.assertEqual(window.text.get("current.first", "current.last"), "00:01:30")
        self.assertEqual(self.errors, [])

    def test_no_source_is_remembered_and_bad_settings_ignored(self):
        self.handy.touch()
        window = self.open()
        window.mic.set(app.NO_SOURCE)
        window.save_settings()
        self.shut(window)
        self.assertEqual(self.open().mic.get(), app.NO_SOURCE)
        app.SETTINGS.write_text("{", encoding="utf-8")
        self.assertEqual(app.load_settings(), {})


if __name__ == "__main__":
    unittest.main()
