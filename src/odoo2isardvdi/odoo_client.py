"""Cliente Odoo vía XML-RPC (stdlib). Odoo 11 no tiene API keys: se usa
usuario + contraseña. Recomendable un usuario dedicado de solo lectura."""
from __future__ import annotations

import xmlrpc.client


def detect_db(url: str) -> str:
    """Si la configuración no indica la base de datos, se intenta averiguar.
    Funciona solo si el servidor permite listar las bases de datos."""
    try:
        dbs = xmlrpc.client.ServerProxy(f"{url.rstrip('/')}/xmlrpc/2/db").list()
    except xmlrpc.client.Fault:
        dbs = []
    if len(dbs) == 1:
        return dbs[0]
    raise LookupError(
        "No se ha podido averiguar la base de datos de Odoo "
        f"({'hay varias: ' + ', '.join(dbs) if dbs else 'el listado está deshabilitado'}). "
        "Ponla en config.toml -> [odoo] db. Pista: entra en Odoo con ?debug=1 en la URL; "
        "el nombre suele aparecer entre paréntesis junto a tu usuario, arriba a la derecha."
    )


class OdooClient:
    def __init__(self, url: str, db: str, username: str, password: str):
        self.url = url.rstrip("/")
        self.db = db or detect_db(self.url)
        self.password = password
        common = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/common", allow_none=True)
        self.uid = common.authenticate(self.db, username, password, {})
        if not self.uid:
            raise PermissionError("Autenticación en Odoo fallida")
        self._models = xmlrpc.client.ServerProxy(f"{self.url}/xmlrpc/2/object", allow_none=True)

    def call(self, model: str, method: str, *args, **kwargs):
        return self._models.execute_kw(self.db, self.uid, self.password, model, method, list(args), kwargs)

    def search_count(self, model, domain) -> int:
        return self.call(model, "search_count", domain)

    def search_read(self, model, domain, fields, **kw):
        return self.call(model, "search_read", domain, fields=fields, **kw)

    def fields_get(self, model: str, lang: str | None = None) -> dict:
        # Sin contexto de idioma Odoo devuelve las etiquetas en inglés
        # ("TIN" en vez de "NIF"), que no coinciden con lo que ves en la web.
        kw = {"context": {"lang": lang}} if lang else {}
        return self.call(model, "fields_get", attributes=["string", "type", "relation", "selection"], **kw)


def m2o_text(value) -> str:
    """Los many2one llegan como [id, 'Nombre visible'] o False -> devolvemos el texto."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return str(value[1])
    if value in (False, None):
        return ""
    return str(value)
