"""Cliente mínimo de la API v4 de IsardVDI (verificado contra el código fuente
de IsardVDI 17.x, component/apiv4/src/api/routes/admin/users.py).

Autenticación: API key personal (Perfil → API key en la web de Isard). Es un
JWT de hasta 1 año de validez, con el rol de quien la genera (admin) y que se
puede revocar en cualquier momento desde el mismo sitio.
"""
from __future__ import annotations

import requests


class IsardClient:
    def __init__(self, url: str, api_key: str, verify_tls: bool = True):
        self.base = url.rstrip("/") + "/api/v4"
        self.session = requests.Session()
        self.session.verify = verify_tls
        self.session.headers["Authorization"] = f"Bearer {api_key}"

    def _req(self, method: str, path: str, **kw):
        r = self.session.request(method, self.base + path, timeout=60, **kw)
        if r.status_code in (401, 403):
            raise PermissionError(
                "API key de Isard rechazada o caducada: genera otra en Perfil → API key "
                "y guárdala con `odoo2isardvdi credentials isard`")
        if not r.ok:
            raise RuntimeError(f"Isard {method} {path} -> {r.status_code}: {r.text[:300]}")
        return r.json() if r.content else None

    # --- categorías y grupos -------------------------------------------------
    def category_id(self, name_or_id: str) -> str:
        cats = self.list_categories()
        for c in cats:
            if name_or_id in (c.get("id"), c.get("name")):
                return c["id"]
        raise LookupError(f"No existe la categoría '{name_or_id}' en Isard (config.toml -> [isard] category). "
                          f"Categorías disponibles: {', '.join(sorted(c.get('name', '') for c in cats))}")

    def list_categories(self) -> list[dict]:
        return self._req("GET", "/admin/items/categories")

    def groups_named(self, name: str) -> list[dict]:
        return [g for g in self._req("GET", "/admin/items/groups") if g.get("name") == name]

    def find_group(self, name: str, category_id: str) -> dict | None:
        return next((g for g in self._req("GET", "/admin/items/groups")
                     if g.get("name") == name and g.get("parent_category") == category_id), None)

    def create_group(self, name: str, category_id: str, description: str) -> dict:
        return self._req("POST", "/admin/item/group", json={
            "name": name, "parent_category": category_id, "description": description,
        })

    # --- usuarios ----------------------------------------------------------
    def list_users(self) -> list[dict]:
        return self._req("GET", "/admin/items/users")

    def create_user(self, data: dict) -> dict:
        return self._req("POST", "/admin/item/user", json=data)

    def update_user(self, user_id: str, data: dict) -> None:
        self._req("PUT", f"/admin/item/user/{user_id}", json=data)

    def add_secondary_group(self, user_ids: list[str], group_id: str) -> None:
        self._req("PUT", "/admin/item/user/secondary-groups/add",
                  json={"ids": user_ids, "secondary_groups": [group_id]})

    def remove_secondary_group(self, user_ids: list[str], group_id: str) -> None:
        self._req("PUT", "/admin/item/user/secondary-groups/delete",
                  json={"ids": user_ids, "secondary_groups": [group_id]})
