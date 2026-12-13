"""CLI con Odoo e Isard falsos en memoria y respuestas del usuario simuladas."""
import xmlrpc.client
from pathlib import Path

import pytest

from odoo2isardvdi import cli, odoo_client
from odoo2isardvdi.exporter import write_csv
from test_syncer import FakeIsard, existing, st

CONFIG = Path(__file__).parent.parent / "config.example.toml"
EDITION = "Docker oinarriak 2027-03"


class FakeOdoo:
    """Solo lo que usan search, export y el diagnóstico (campos de config.example.toml)."""

    def __init__(self, admissions):
        self.editions = [{"id": 7, "name": EDITION}, {"id": 8, "name": "Docker aurreratua 2027-05"}]
        self.admissions = admissions

    @staticmethod
    def _match(rec, domain):
        for f, op, v in domain:
            x = rec.get(f)
            x = x[0] if isinstance(x, list) else x
            if not {"=": lambda: x == v, "in": lambda: x in v,
                    "ilike": lambda: v.lower() in str(x).lower()}[op]():
                return False
        return True

    def search_read(self, model, domain, fields, **kw):
        recs = self.editions if model == "op.batch" else self.admissions
        return [dict(r) for r in recs if self._match(r, domain)]

    def fields_get(self, model, lang=None):
        if model != "op.admission":
            return {}
        return {"state": {"type": "selection", "string": "Estado",
                          "selection": [["draft", "Borrador"], ["done", "Hecho"]]},
                "batch_id": {"type": "many2one", "string": "Edición", "relation": "op.batch"}}


def admission(dni, name="AINHOA", last="ETXEBERRIA ALKORTA", email="a@x.eus", state="done", batch=7):
    return {"vat": dni, "name": name, "last_name": last, "email": email, "mobile": "",
            "student_center": False, "application_date": "2027-01-10",
            "batch_id": [batch, EDITION], "state": state}


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Devuelve (isard, odoo, answers). `answers` es la lista de respuestas a input();
    cada pregunta queda en `asked` junto con las llamadas a Isard hechas hasta ese momento."""
    isard = FakeIsard([existing("11111111h")])
    odoo = FakeOdoo([admission("11111111H"), admission("12345678-Z", name="jon", last="ibarra")])
    monkeypatch.setattr(cli, "_isard", lambda cfg: isard)
    monkeypatch.setattr(cli, "_odoo", lambda cfg: odoo)
    monkeypatch.setattr(cli, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "Comun-1234")
    answers, asked = [], []

    def fake_input(prompt=""):
        asked.append((prompt, list(isard.calls)))
        if not answers:
            raise AssertionError(f"Pregunta inesperada: {prompt!r}")
        return answers.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    return isard, odoo, answers, asked, tmp_path


def run(*argv):
    return cli.main(["-c", str(CONFIG), *argv])


def course_folder(tmp_path):
    folder = tmp_path / EDITION
    write_csv([st("11111111h"), st("12345678z")], folder)
    return folder


# --- sync / run: sin --apply no se modifica nada -----------------------------

def test_sync_without_apply_changes_nothing(env):
    isard, _, answers, asked, tmp = env
    folder = course_folder(tmp)
    assert run("sync", str(folder), "--group", "g") == 0
    assert isard.calls == [] and not (folder / "informe_sync.csv").exists()
    assert asked == []  # ni siquiera pregunta por las contraseñas aleatorias


def test_yes_without_apply_changes_nothing(env):
    isard, _, _, _, tmp = env
    assert run("sync", str(course_folder(tmp)), "--group", "g", "--yes") == 0
    assert isard.calls == []


def test_run_without_apply_changes_nothing(env):
    isard, _, _, _, tmp = env
    assert run("run", "7", "--group", "g", "--password-prompt") == 0
    assert isard.calls == []
    assert (tmp / EDITION / "alumnos.csv").exists()


# --- con --apply se confirma antes del primer cambio --------------------------

def test_apply_asks_before_first_change_and_no_cancels(env):
    isard, _, answers, asked, tmp = env
    answers += ["s", "n"]  # contraseñas aleatorias: sí; aplicar: no
    assert run("sync", str(course_folder(tmp)), "--group", "g", "--apply") == 1
    assert "Aplicar" in asked[-1][0]
    assert isard.calls == []


def test_apply_confirmed(env):
    isard, _, answers, asked, tmp = env
    folder = course_folder(tmp)
    answers += ["s", "s"]
    assert run("sync", str(folder), "--group", "g", "--apply") == 0
    assert all(calls == [] for _, calls in asked)  # todas las preguntas, antes del primer cambio
    assert isard.calls[0] == ("create_group", "g")
    assert (folder / "informe_sync.csv").exists() and (folder / "contrasenas.csv").exists()


def test_apply_password_question_comes_before_odoo(env):
    isard, odoo, answers, _, tmp = env
    odoo.search_read = lambda *a, **k: pytest.fail("no debería descargar nada de Odoo")
    answers += ["n"]
    assert run("run", "7", "--group", "g", "--apply") == 1
    assert isard.calls == []


def test_apply_yes_does_not_ask(env):
    isard, _, _, _, tmp = env
    folder = tmp / EDITION
    assert run("run", "7", "--group", "g", "--apply", "--yes") == 0
    assert ("create_user", "12345678z") in isard.calls
    assert (folder / "informe_sync.csv").exists()


def test_apply_with_common_password(env):
    isard, _, answers, _, tmp = env
    answers += ["s"]
    assert run("sync", str(course_folder(tmp)), "--group", "g", "--apply", "--password-prompt") == 0
    assert next(u for u in isard.users if u["username"] == "12345678z")["password"] == "Comun-1234"
    assert not (tmp / EDITION / "contrasenas.csv").exists()


def test_dry_run_option_is_gone(env):
    with pytest.raises(SystemExit):
        run("sync", "x", "--dry-run")


# --- modo interactivo ---------------------------------------------------------

def test_interactive_full_flow(env, capsys):
    isard, _, answers, asked, tmp = env
    # curso, número, guardar CSV, grupo (propuesto), contraseñas (aleatorias), aplicar
    answers += ["docker", "1", "s", "", "", "s"]
    assert run() == 0
    out = capsys.readouterr().out
    assert "  1)      7  Docker oinarriak 2027-03" in out and "done:2" in out
    assert "Alumnos admitidos: 2" in out and "Jon Ibarra" in out
    assert all(calls == [] for _, calls in asked)
    assert "Aplicar estos cambios en Isard" in asked[-1][0]
    assert isard.calls[0] == ("create_group", "27-03-docker")
    folder = tmp / EDITION
    for name in ("alumnos.csv", "informe_sync.csv", "contrasenas.csv"):
        assert (folder / name).exists()


def test_interactive_no_at_the_end_changes_nothing(env):
    isard, _, answers, _, tmp = env
    answers += ["docker", "1", "s", "", "c", "n"]
    assert run() == 1
    assert isard.calls == []
    assert (tmp / EDITION / "alumnos.csv").exists()


def test_interactive_no_to_csv_writes_nothing(env):
    isard, _, answers, _, tmp = env
    answers += ["docker", "1", "n"]
    assert run() == 1
    assert isard.calls == [] and not (tmp / EDITION).exists()


def test_interactive_invalid_number_is_asked_again_and_empty_cancels(env):
    isard, _, answers, _, tmp = env
    answers += ["docker", "9", "x", ""]
    assert run() == 1
    assert isard.calls == []


def test_interactive_without_admitted_shows_diagnosis_and_exits(env, capsys):
    isard, odoo, answers, asked, tmp = env
    odoo.admissions = [admission("11111111h", state="draft")]
    answers += ["docker", "1"]
    assert run() == 1
    out = capsys.readouterr()
    assert "Diagnóstico" in out.out and "draft" in out.out
    assert "Ninguna solicitud" in out.err
    assert len(asked) == 2  # no se ofrece nada más (p. ej. usar draft)
    assert isard.calls == [] and not (tmp / EDITION).exists()


def test_interactive_ctrl_c_changes_nothing(env, monkeypatch):
    isard, _, answers, _, _ = env
    answers += ["docker", "1", "s", ""]

    def ctrl_c(prompt=""):
        if answers:
            return answers.pop(0)
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", ctrl_c)
    assert run() == 130
    assert isard.calls == []


# --- fallo corregido en OdooClient ----------------------------------------------

def test_odoo_authenticates_with_detected_db(monkeypatch):
    seen = []

    class Proxy:
        def __init__(self, url, **kw):
            pass

        def authenticate(self, db, user, pw, ctx):
            seen.append(db)
            return 1

    monkeypatch.setattr(xmlrpc.client, "ServerProxy", Proxy)
    monkeypatch.setattr(odoo_client, "detect_db", lambda url: "detectada")
    assert odoo_client.OdooClient("https://odoo", "", "u", "p").db == "detectada"
    assert seen == ["detectada"]


def test_apply_without_changes_does_not_ask_nor_say_applying(env, capsys):
    isard, _, answers, asked, tmp = env
    isard.users = [existing("11111111h", sec=["g-g"]), existing("12345678z", sec=["g-g"])]
    isard.groups.append({"id": "g-g", "name": "g", "parent_category": "cat"})
    assert run("sync", str(course_folder(tmp)), "--group", "g", "--apply", "--yes") == 0
    out = capsys.readouterr().out
    assert "No hay nada que cambiar" in out and "Aplicando" not in out
    assert "solo se comprueban los miembros" in out and "Miembros del grupo en Isard: 2" in out
    assert isard.calls == []
