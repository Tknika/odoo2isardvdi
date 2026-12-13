"""Paso 2: alumnos.csv -> IsardVDI. Deja Isard exactamente como dice el CSV:
  - crea el grupo del curso si no existe
  - da de alta a los nuevos y añade el grupo a los existentes
  - corrige nombre y (según la política) email
  - quita el grupo a quien ya no está en el CSV (bajas)
Es idempotente: ejecutarlo dos veces seguidas no cambia nada la segunda vez.
Primero se calcula el plan leyendo Isard (plan) y después se aplica (apply)."""
from __future__ import annotations

import csv
import secrets
import string
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable

from .isard_client import IsardClient
from .models import Student
from .normalize import dni_is_valid


class EmailPolicy(str, Enum):
    ASK = "ask"
    OVERWRITE = "overwrite"
    KEEP = "keep"


@dataclass
class Outcome:
    dni: str
    name: str
    action: str
    detail: str = ""


OK_ACTIONS = {"created", "added_to_group", "updated", "unchanged"}


@dataclass
class SyncResult:
    outcomes: list[Outcome] = field(default_factory=list)
    new_passwords: list[tuple[Student, str]] = field(default_factory=list)
    group_members: int | None = None

    def log(self, dni: str, name: str, action: str, detail: str = "") -> None:
        self.outcomes.append(Outcome(dni, name, action, detail))
        print(f"  [{action:15}] {dni:10} {name}  {detail}")

    @property
    def expected_members(self) -> int:
        return sum(o.action in OK_ACTIONS for o in self.outcomes)


def random_password(length: int = 14) -> str:
    """Contraseña aleatoria con mayúsculas, minúsculas, dígitos y símbolo, para
    cumplir cualquier política de contraseñas razonable de Isard."""
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length - 1)) + secrets.choice("!$%&*+-=?")
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


def ask_email(s: Student, old: str) -> str:
    """Devuelve 'overwrite' | 'keep' | 'overwrite_all' | 'keep_all'."""
    opts = {"s": "overwrite", "n": "keep", "S": "overwrite_all", "N": "keep_all"}
    while True:
        a = input(f"    Email distinto para {s.full_name}: Isard='{old}' Odoo='{s.email}'.\n"
                  f"    ¿Sobrescribir? [s]í / [n]o / [S]í a todos / [N]o a todos: ").strip()
        if a in opts:
            return opts[a]


@dataclass
class Change:
    """Lo que se hará con un alumno: `ops` son las llamadas a Isard pendientes."""
    outcome: Outcome
    ops: list[Callable[[], None]] = field(default_factory=list)
    new_user: Student | None = None  # si se crea el usuario
    password: str = ""               # se decide en apply()


@dataclass
class Plan(SyncResult):
    """Lo que haría la sincronización, calculado solo LEYENDO Isard."""
    edition_name: str = ""
    create_group: bool = False
    changes: list[Change] = field(default_factory=list)
    leavers: list[dict] = field(default_factory=list)

    def count(self, action: str) -> int:
        return sum(o.action == action for o in self.outcomes)

    @property
    def has_changes(self) -> bool:
        return self.create_group or any(c.ops for c in self.changes) or bool(self.leavers)

    def summary(self, group_name: str) -> str:
        lines = [f"Resumen para el grupo '{group_name}':"]
        if self.create_group:
            lines.append("  - crear el grupo")
        for action, label in [("created", "usuarios nuevos"), ("added_to_group", "añadidos al grupo"),
                              ("updated", "datos actualizados"), ("removed", "bajas (se les quita el grupo)"),
                              ("unchanged", "sin cambios"), ("skipped", "omitidos")]:
            if n := self.count(action):
                lines.append(f"  - {label}: {n}")
        if not self.has_changes:
            lines.append("  No hay nada que cambiar en Isard.")
        return "\n".join(lines)


class Syncer:
    """Dos fases: `plan()` solo lee Isard y calcula lo que hay que hacer;
    `apply(plan)` hace los cambios. `sync()` hace las dos seguidas."""

    def __init__(self, isard: IsardClient, cfg_isard: dict, group_name: str, *,
                 email_policy: EmailPolicy = EmailPolicy.ASK,
                 fixed_password: str | None = None,
                 ask: Callable[[Student, str], str] = ask_email):
        self.isard = isard
        self.cfg = cfg_isard
        self.group_name = group_name
        self.email_policy = email_policy
        self.fixed_password = fixed_password
        self.ask = ask
        self.category_id = ""
        self.primary_group_id = ""
        self.course_group_id = ""

    # a) grupo del curso ---------------------------------------------------
    def _find_groups(self) -> bool:
        """Devuelve True si hay que crear el grupo del curso."""
        self.category_id = self.isard.category_id(self.cfg["category"])
        primary = self.isard.find_group(self.cfg["primary_group"], self.category_id)
        if not primary:
            cats = {c["id"]: c.get("name", "") for c in self.isard.list_categories()}
            elsewhere = [cats.get(g["parent_category"], g["parent_category"])
                         for g in self.isard.groups_named(self.cfg["primary_group"])]
            raise LookupError(f"No existe el grupo '{self.cfg['primary_group']}' en la categoría "
                              f"'{self.cfg['category']}'"
                              + (f"; sí existe en: {', '.join(elsewhere)}" if elsewhere else ""))
        self.primary_group_id = primary["id"]
        group = self.isard.find_group(self.group_name, self.category_id)
        if group:
            print(f"Grupo '{self.group_name}' ya existe: se reutiliza")
            self.course_group_id = group["id"]
            return False
        print(f"Grupo '{self.group_name}' no existe: se creará")
        self.course_group_id = f"<nuevo:{self.group_name}>"  # se sustituye en apply()
        return True

    # b/c) plan ----------------------------------------------------------------
    def plan(self, students: list[Student], edition_name: str) -> Plan:
        if not students:
            raise ValueError("El CSV está vacío: no se sincroniza nada (evita vaciar el grupo por error)")
        plan = Plan(edition_name=edition_name, create_group=self._find_groups())
        users = {(u.get("username") or "").lower(): u for u in self.isard.list_users()
                 if u.get("category") == self.category_id
                 and u.get("provider") == self.cfg["user_provider"]}
        wanted = set()
        for s in students:
            if not dni_is_valid(s.dni):
                plan.log(s.dni, s.full_name, "skipped", "DNI vacío o no válido")
            elif s.dni in wanted:
                plan.log(s.dni, s.full_name, "skipped", "DNI repetido en el CSV")
            else:
                wanted.add(s.dni)
                existing = users.get(s.dni)
                change = self._plan_update(s, existing, plan) if existing else self._plan_create(s, plan)
                plan.changes.append(change)
        plan.leavers = [u for name, u in users.items()
                        if self.course_group_id in (u.get("secondary_groups") or []) and name not in wanted]
        for u in plan.leavers:
            plan.log(u.get("username", ""), u.get("name", ""), "removed", "ya no está matriculado")
        return plan

    def _plan_create(self, s: Student, plan: Plan) -> Change:
        data = {
            "provider": self.cfg["user_provider"],
            "category": self.category_id,
            "group": self.primary_group_id,
            "role": self.cfg.get("role", "user"),
            "username": s.dni,
            "name": s.full_name,
            "email": s.email,
            "email_verified": True,  # el email viene de Odoo: lo damos por verificado
        }
        plan.log(s.dni, s.full_name, "created")
        change = Change(plan.outcomes[-1], new_user=s)
        change.ops.append(lambda: self.isard.create_user(
            {**data, "secondary_groups": [self.course_group_id], "password": change.password}))
        return change

    def _plan_update(self, s: Student, u: dict, plan: Plan) -> Change:
        if u.get("group") != self.primary_group_id:
            plan.log(s.dni, s.full_name, "skipped",
                     f"su grupo principal no es '{self.cfg['primary_group']}' ({u.get('group')})")
            return Change(plan.outcomes[-1])
        changes, ops = [], []
        if self.course_group_id not in (u.get("secondary_groups") or []):
            ops.append(lambda: self.isard.add_secondary_group([u["id"]], self.course_group_id))
            changes.append("grupo")
        data = {}
        if u.get("name") != s.full_name:
            data["name"] = s.full_name
        old_email = (u.get("email") or "").strip().lower()
        if old_email != s.email and self._should_overwrite(s, old_email):
            data["email"] = s.email
        # Siempre junto con un cambio de email: si no, Isard quita la verificación
        # (y puede enviar un correo de verificación al alumno).
        if "email" in data or not u.get("email_verified"):
            data["email_verified"] = True
        if data:
            ops.append(lambda: self.isard.update_user(u["id"], data))
        changes += ["email verificado" if k == "email_verified" else k for k in data]
        if not changes:
            plan.log(s.dni, s.full_name, "unchanged")
        else:
            action = "added_to_group" if "grupo" in changes else "updated"
            plan.log(s.dni, s.full_name, action, "cambios: " + ", ".join(changes))
        return Change(plan.outcomes[-1], ops)

    def _should_overwrite(self, s: Student, old: str) -> bool:
        if self.email_policy is EmailPolicy.ASK:
            answer = self.ask(s, old)
            if answer.endswith("_all"):
                self.email_policy = EmailPolicy(answer.removesuffix("_all"))
            return answer.startswith("overwrite")
        return self.email_policy is EmailPolicy.OVERWRITE

    # aplicar ----------------------------------------------------------------
    def apply(self, plan: Plan) -> Plan:
        """Ejecuta el plan. Un fallo con un alumno no detiene al resto: queda en el informe."""
        if plan.create_group:
            self.course_group_id = self.isard.create_group(
                self.group_name, self.category_id, plan.edition_name)["id"]
            print(f"Grupo '{self.group_name}' creado")
        for c in plan.changes:
            try:
                if c.new_user:
                    c.password = self.fixed_password or random_password()
                for op in c.ops:
                    op()
                if c.new_user and not self.fixed_password:
                    plan.new_passwords.append((c.new_user, c.password))
            except Exception as e:
                c.outcome.action, c.outcome.detail = "error", str(e)
                print(f"  [error          ] {c.outcome.dni:10} {c.outcome.name}  {e}")
        if plan.leavers:
            try:
                self.isard.remove_secondary_group([u["id"] for u in plan.leavers], self.course_group_id)
            except Exception as e:
                for o in plan.outcomes:
                    if o.action == "removed":
                        o.action, o.detail = "error", f"no se ha podido quitar del grupo: {e}"
                print(f"  ✘ Error al dar de baja: {e}")
        plan.group_members = self.count_members()
        return plan

    def sync(self, students: list[Student], edition_name: str) -> Plan:
        return self.apply(self.plan(students, edition_name))

    # d) verificación --------------------------------------------------------
    def count_members(self) -> int:
        return sum(1 for u in self.isard.list_users()
                   if self.course_group_id in (u.get("secondary_groups") or []))


def write_report(result: SyncResult, folder: Path) -> Path:
    path = folder / "informe_sync.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["dni", "nombre", "accion", "detalle"])
        w.writerows([o.dni, o.name, o.action, o.detail] for o in result.outcomes)
    path.chmod(0o600)
    return path


def append_passwords(result: SyncResult, folder: Path) -> Path | None:
    """Las contraseñas generadas se AÑADEN (nunca se sobrescriben) a
    contrasenas.csv: en la siguiente ejecución esos usuarios ya existen y no se
    vuelve a generar nada, así que este fichero es la única copia."""
    if not result.new_passwords:
        return None
    path = folder / "contrasenas.csv"
    is_new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if is_new:
            w.writerow(["dni", "nombre", "email", "contrasena", "fecha_alta"])
        now = time.strftime("%Y-%m-%d %H:%M")
        w.writerows([s.dni, s.full_name, s.email, pw, now] for s, pw in result.new_passwords)
    path.chmod(0o600)
    return path
