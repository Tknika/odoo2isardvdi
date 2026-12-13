"""Paso 2: alumnos.csv -> IsardVDI. Deja Isard exactamente como dice el CSV:
  - crea el grupo del curso si no existe
  - da de alta a los nuevos y añade el grupo a los existentes
  - corrige nombre y (según la política) email
  - quita el grupo a quien ya no está en el CSV (bajas)
Es idempotente: ejecutarlo dos veces seguidas no cambia nada la segunda vez."""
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


class Syncer:
    def __init__(self, isard: IsardClient, cfg_isard: dict, group_name: str, *,
                 dry_run: bool = False, email_policy: EmailPolicy = EmailPolicy.ASK,
                 fixed_password: str | None = None,
                 ask: Callable[[Student, str], str] = ask_email):
        self.isard = isard
        self.cfg = cfg_isard
        self.group_name = group_name
        self.dry_run = dry_run
        self.email_policy = email_policy
        self.fixed_password = fixed_password
        self.ask = ask
        self.category_id = ""
        self.primary_group_id = ""
        self.course_group_id = ""

    # a) grupo del curso ---------------------------------------------------
    def ensure_groups(self, edition_name: str) -> None:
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
        elif self.dry_run:
            print(f"[dry-run] Se crearía el grupo '{self.group_name}'")
            self.course_group_id = f"<nuevo:{self.group_name}>"
        else:
            self.course_group_id = self.isard.create_group(self.group_name, self.category_id, edition_name)["id"]
            print(f"Grupo '{self.group_name}' creado")

    # b/c) usuarios ----------------------------------------------------------
    def sync(self, students: list[Student], edition_name: str) -> SyncResult:
        if not students:
            raise ValueError("El CSV está vacío: no se sincroniza nada (evita vaciar el grupo por error)")
        self.ensure_groups(edition_name)
        users = {(u.get("username") or "").lower(): u for u in self.isard.list_users()
                 if u.get("category") == self.category_id
                 and u.get("provider") == self.cfg["user_provider"]}
        result = SyncResult()
        wanted = set()
        for s in students:
            try:
                if not dni_is_valid(s.dni):
                    result.log(s.dni, s.full_name, "skipped", "DNI vacío o no válido")
                    continue
                wanted.add(s.dni)
                existing = users.get(s.dni)
                if existing:
                    self._update_existing(s, existing, result)
                else:
                    self._create(s, result)
            except Exception as e:  # un fallo no detiene al resto; queda en el informe
                result.log(s.dni, s.full_name, "error", str(e))
        self._remove_leavers(users, wanted, result)
        if not self.dry_run:
            result.group_members = self.count_members()
        return result

    def _create(self, s: Student, result: SyncResult) -> None:
        password = self.fixed_password or random_password()
        data = {
            "provider": self.cfg["user_provider"],
            "category": self.category_id,
            "group": self.primary_group_id,
            "secondary_groups": [self.course_group_id],
            "role": self.cfg.get("role", "user"),
            "username": s.dni,
            "name": s.full_name,
            "email": s.email,
            "email_verified": True,  # el email viene de Odoo: lo damos por verificado
            "password": password,
        }
        if not self.dry_run:
            self.isard.create_user(data)
        if not self.fixed_password:
            result.new_passwords.append((s, password))
        result.log(s.dni, s.full_name, "created")

    def _update_existing(self, s: Student, u: dict, result: SyncResult) -> None:
        if u.get("group") != self.primary_group_id:
            result.log(s.dni, s.full_name, "skipped",
                       f"su grupo principal no es '{self.cfg['primary_group']}' ({u.get('group')})")
            return
        changes = []
        if self.course_group_id not in (u.get("secondary_groups") or []):
            if not self.dry_run:
                self.isard.add_secondary_group([u["id"]], self.course_group_id)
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
        if data and not self.dry_run:
            self.isard.update_user(u["id"], data)
        changes += ["email verificado" if k == "email_verified" else k for k in data]
        if not changes:
            result.log(s.dni, s.full_name, "unchanged")
        else:
            action = "added_to_group" if "grupo" in changes else "updated"
            result.log(s.dni, s.full_name, action, "cambios: " + ", ".join(changes))

    def _should_overwrite(self, s: Student, old: str) -> bool:
        if self.email_policy is EmailPolicy.ASK:
            answer = self.ask(s, old)
            if answer.endswith("_all"):
                self.email_policy = EmailPolicy(answer.removesuffix("_all"))
            return answer.startswith("overwrite")
        return self.email_policy is EmailPolicy.OVERWRITE

    # bajas ------------------------------------------------------------------
    def _remove_leavers(self, users: dict, wanted: set[str], result: SyncResult) -> None:
        leavers = [u for name, u in users.items()
                   if self.course_group_id in (u.get("secondary_groups") or []) and name not in wanted]
        if leavers and not self.dry_run:
            self.isard.remove_secondary_group([u["id"] for u in leavers], self.course_group_id)
        for u in leavers:
            result.log(u.get("username", ""), u.get("name", ""), "removed", "ya no está matriculado")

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
