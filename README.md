# odoo2isardvdi

Sincroniza los alumnos matriculados (estado "Hecho") en una edición de curso de
OpenEduCat/Odoo (`op.batch`) con IsardVDI (API v4): crea el grupo del curso, da
de alta o actualiza a los usuarios (usuario = DNI en minúsculas, grupo principal
`Irakasleak`, grupo del curso como secundario), quita el grupo a quien se ha
dado de baja y comprueba el número final de miembros.

Es idempotente: cada ejecución deja Isard igual que la última versión de Odoo.

## Instalación

    git clone https://github.com/Tknika/odoo2isardvdi.git
    cd odoo2isardvdi
    python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
    cp config.example.toml config.toml        # y rellenar
    .venv/bin/odoo2isardvdi credentials          # secretos -> llavero del sistema

## Uso

La forma más cómoda es el modo interactivo, sin parámetros:

    odoo2isardvdi

Pregunta qué curso buscar, enseña las ediciones numeradas (con sus solicitudes
por estado) para elegir una, muestra los alumnos admitidos y los avisos (DNI
no válido, sin email, duplicados) antes de guardar `alumnos.csv`, propone el
nombre del grupo, pregunta por las contraseñas y enseña el plan contra Isard.
Solo se modifica Isard si al final respondes «s» a «¿Aplicar estos cambios en
Isard?». Cancelar (o Ctrl+C) en cualquier pregunta anterior no toca Isard. Si la
edición no tiene ninguna solicitud admitida, enseña el diagnóstico y sale.

También por comandos:

    odoo2isardvdi search "<parte del nombre>"     # Odoo: ID de la edición y solicitudes por estado
    odoo2isardvdi export <ID>                     # -> "<Nombre de la edición>/alumnos.csv"
    odoo2isardvdi sync "<Nombre de la edición>"   # enseña lo que haría (también prueba la conexión con Isard)
    odoo2isardvdi sync "<Nombre de la edición>" --apply   # lo aplica, tras enseñar el resumen y confirmar
    odoo2isardvdi run <ID> --group <grupo>        # export + sync de una vez (grupo: máx. 15 caracteres)

Por precaución, `sync` y `run` **sin `--apply` no modifican Isard**: solo leen
Isard y enseñan el plan (grupo a crear, usuarios nuevos, actualizaciones, altas
en el grupo y bajas). Con `--apply` enseñan ese mismo plan y piden confirmación
[s/N] antes del primer cambio. Para automatizar, `--yes` se salta las
confirmaciones (sin `--apply` no hace nada):

    odoo2isardvdi run <ID> --apply --yes --group <grupo> --on-email-mismatch keep

(en una ejecución desatendida conviene `--on-email-mismatch keep` u `overwrite`,
porque por defecto se pregunta qué hacer si el email de Isard no coincide con el
de Odoo).

Contraseñas de los usuarios nuevos: con `--password-prompt` se pide una común
para todos; si no, se genera una aleatoria para cada uno. Sin `--password-prompt`
y con `--apply`, se pide confirmación antes de descargar nada de Odoo.

`<ID>` es el número que aparece en la URL de Odoo al abrir la edición
(`...&id=<ID>&view_type=form&model=op.batch`).

Ficheros en la carpeta de cada curso (permisos 600):

- `alumnos.csv`: lo descargado de Odoo (se regenera en cada `export`).
- `informe_sync.csv`: qué se ha hecho con cada alumno en la última ejecución.
- `contrasenas.csv`: contraseñas aleatorias de los usuarios nuevos. Solo se le
  añaden líneas: es la única copia.

El `.gitignore` es una lista blanca: las carpetas con datos personales y
`config.toml` nunca se suben a git.

## Mantenimiento

Si algún día cambian los campos en Odoo y `export` falla o deja columnas
vacías, `odoo2isardvdi discover` (no aparece en la ayuda) lista todos los campos de
las solicitudes (`op.admission`) con su nombre técnico y su etiqueta en
castellano. Con eso se corrige la sección `[odoo.fields]` de `config.toml`.

Si `export` no encuentra ninguna solicitud, muestra un diagnóstico: los estados
posibles, cuántas solicitudes tiene la edición en cada estado y otros campos
que enlazan con la edición.
