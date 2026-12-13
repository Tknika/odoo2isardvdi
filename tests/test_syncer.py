import copy

import pytest

from odoo2isardvdi.models import Student
from odoo2isardvdi.syncer import EmailPolicy, Syncer

CFG = {"category": "default", "primary_group": "Irakasleak", "user_provider": "local", "role": "user"}


class FakeIsard:
    def __init__(self, users=None):
        self.groups = [{"id": "g-irak", "name": "Irakasleak", "parent_category": "cat"}]
        self.users = users or []
        self.calls = []

    def category_id(self, name):
        return "cat"

    def list_categories(self):
        return [{"id": "cat", "name": "Alumnos"}, {"id": "other", "name": "Otra"}]

    def groups_named(self, name):
        return [g for g in self.groups if g["name"] == name]

    def find_group(self, name, cat):
        return next((g for g in self.groups if g["name"] == name and g["parent_category"] == cat), None)

    def create_group(self, name, cat, desc):
        g = {"id": f"g-{name}", "name": name, "parent_category": cat}
        self.groups.append(g)
        self.calls.append(("create_group", name))
        return g

    def list_users(self):
        return copy.deepcopy(self.users)

    def create_user(self, data):
        self.users.append({**data, "id": f"u-{data['username']}"})
        self.calls.append(("create_user", data["username"]))

    def _u(self, uid):
        return next(u for u in self.users if u["id"] == uid)

    def update_user(self, uid, data):
        self._u(uid).update(data)
        self.calls.append(("update_user", uid, tuple(sorted(data))))

    def add_secondary_group(self, ids, gid):
        for i in ids:
            self._u(i).setdefault("secondary_groups", []).append(gid)
        self.calls.append(("add", tuple(ids)))

    def remove_secondary_group(self, ids, gid):
        for i in ids:
            self._u(i)["secondary_groups"].remove(gid)
        self.calls.append(("remove", tuple(ids)))


def st(dni, email="a@x.eus", first="Ainhoa", last="Etxeberria Alkorta"):
    return Student(dni, first, last, email, "", "", "", "Docker oinarriak 2027-03")


def existing(dni, group="g-irak", email="a@x.eus", name="Ainhoa Etxeberria Alkorta", sec=(), verified=True):
    return {"id": f"u-{dni}", "username": dni, "category": "cat", "provider": "local",
            "group": group, "email": email, "name": name, "secondary_groups": list(sec),
            "email_verified": 1734000000 if verified else False}


def test_full_flow_and_idempotency():
    isard = FakeIsard([existing("11111111h"), existing("22222222j", group="g-otro")])
    students = [st("11111111h"), st("22222222j"), st("12345678z"), st("00000000x")]  # el último: DNI inválido
    r = Syncer(isard, CFG, "27-03-docker").sync(students, "Docker oinarriak 2027-03")
    actions = {o.dni: o.action for o in r.outcomes}
    assert actions == {"11111111h": "added_to_group", "22222222j": "skipped",
                       "12345678z": "created", "00000000x": "skipped"}
    assert r.group_members == r.expected_members == 2
    assert len(r.new_passwords) == 1

    isard.calls.clear()
    r2 = Syncer(isard, CFG, "27-03-docker").sync(students, "Docker oinarriak 2027-03")
    assert isard.calls == []  # segunda ejecución: nada que hacer
    assert {o.action for o in r2.outcomes} == {"unchanged", "skipped"}


def test_leaver_is_removed():
    isard = FakeIsard()
    Syncer(isard, CFG, "g").sync([st("11111111h"), st("12345678z")], "x")
    r = Syncer(isard, CFG, "g").sync([st("12345678z")], "x")
    assert [o.dni for o in r.outcomes if o.action == "removed"] == ["11111111h"]
    assert r.group_members == 1


def test_email_and_name_fixed():
    isard = FakeIsard([existing("11111111h", email="viejo@x.eus", name="AINHOA ETXEBERRIA")])
    Syncer(isard, CFG, "g", email_policy=EmailPolicy.OVERWRITE).sync([st("11111111h")], "x")
    u = isard.users[0]
    assert (u["email"], u["name"]) == ("a@x.eus", "Ainhoa Etxeberria Alkorta")


def test_plan_changes_nothing_then_apply_does():
    isard = FakeIsard([existing("11111111h"), existing("33333333p", sec=["g-g"])])
    isard.groups.append({"id": "g-g", "name": "g", "parent_category": "cat"})
    syncer = Syncer(isard, CFG, "g")
    plan = syncer.plan([st("11111111h"), st("12345678z")], "x")
    assert isard.calls == []
    assert plan.has_changes and (plan.count("created"), plan.count("added_to_group"),
                                 plan.count("removed")) == (1, 1, 1)
    syncer.apply(plan)
    assert [c[0] for c in isard.calls] == ["add", "create_user", "remove"]
    assert plan.group_members == plan.expected_members == 2


def test_new_group_is_created_first_and_used():
    isard = FakeIsard()
    plan = Syncer(isard, CFG, "nuevo").sync([st("12345678z")], "Edición")
    assert isard.calls[0] == ("create_group", "nuevo")
    assert isard.users[0]["secondary_groups"] == ["g-nuevo"]
    assert plan.group_members == 1 and len(plan.new_passwords) == 1


def test_error_on_one_student_does_not_stop_the_rest():
    isard = FakeIsard()
    original = isard.create_user
    def create_user(data):
        if data["username"] == "12345678z":
            raise RuntimeError("fallo simulado")
        original(data)
    isard.create_user = create_user
    plan = Syncer(isard, CFG, "g").sync([st("12345678z"), st("11111111h")], "x")
    assert {o.dni: o.action for o in plan.outcomes} == {"12345678z": "error", "11111111h": "created"}
    assert [s.dni for s, _ in plan.new_passwords] == ["11111111h"]
    assert plan.group_members == plan.expected_members == 1


def test_duplicate_dni_is_skipped():
    plan = Syncer(FakeIsard(), CFG, "g").plan([st("12345678z"), st("12345678z")], "x")
    assert [o.action for o in plan.outcomes] == ["created", "skipped"]


def test_primary_group_in_other_category_is_explained():
    isard = FakeIsard()
    isard.groups[0]["parent_category"] = "other"
    with pytest.raises(LookupError, match="sí existe en: Otra"):
        Syncer(isard, CFG, "g").sync([st("12345678z")], "x")


def test_email_verified_on_create_and_existing():
    isard = FakeIsard([existing("11111111h", verified=False)])
    Syncer(isard, CFG, "g").sync([st("11111111h"), st("12345678z")], "x")
    assert all(u["email_verified"] for u in isard.users)
    isard.calls.clear()
    Syncer(isard, CFG, "g").sync([st("11111111h"), st("12345678z")], "x")
    assert isard.calls == []  # idempotente


def test_email_change_keeps_verification():
    isard = FakeIsard([existing("11111111h", email="viejo@x.eus")])
    Syncer(isard, CFG, "g", email_policy=EmailPolicy.OVERWRITE).sync([st("11111111h")], "x")
    assert ("update_user", "u-11111111h", ("email", "email_verified")) in isard.calls
