"""@file
Reloj de fichadas: la base MSSQL de la ticketera y su sincronización.

Cada reloj es de una empresa, porque el legajo que manda el reloj sólo identifica al empleado dentro de
su empresa. La sincronización trae las filas nuevas por `Logid`, en lotes, y guarda **todas** como
fichadas crudas (`hr.attendance.punch`), tengan o no empleado: las de un legajo que todavía no está
cargado quedan *sin vincular* y se procesan cuando RR. HH. carga el legajo.
"""
import logging
import re
from datetime import datetime, time

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

## Identificador SQL simple (sin corchetes ni puntos): schema y tabla se interpolan en la consulta.
SQL_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
## Valores de `CheckType` del reloj.
CHECK_TYPES = {"0": "in", "1": "out"}
DEFAULT_TZ = "America/Argentina/Cordoba"


class HrAttendanceClock(models.Model):
    """Origen de fichadas: una tabla `Checkinout` en un servidor MSSQL."""

    _name = "hr.attendance.clock"
    _description = "Reloj de fichadas"
    _order = "name"

    name = fields.Char(string="Nombre", required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", string="Empresa", required=True, default=lambda self: self.env.company,
        help="Los legajos que manda este reloj se buscan entre los empleados de esta empresa.",
    )
    host = fields.Char(string="Servidor", required=True)
    port = fields.Integer(string="Puerto", default=1433, required=True)
    database = fields.Char(string="Base de datos", required=True)
    db_schema = fields.Char(string="Schema", default="dbo", required=True)
    table_name = fields.Char(string="Tabla", default="Checkinout", required=True)
    username = fields.Char(string="Usuario", required=True)
    password = fields.Char(string="Contraseña", groups="base.group_system", copy=False)
    tz = fields.Selection(
        selection=lambda self: [(tz, tz) for tz in pytz.common_timezones],
        string="Zona horaria del reloj", default=DEFAULT_TZ, required=True,
        help="El reloj guarda la hora local; se convierte a UTC al importar.",
    )
    sync_from = fields.Date(
        string="Importar desde",
        help="No trae fichadas anteriores a esta fecha. Sirve para no importar la historia vieja en la "
        "primera sincronización.",
    )
    batch_size = fields.Integer(string="Filas por lote", default=2000, required=True)
    duplicate_window = fields.Integer(
        string="Ventana de duplicados (min)", default=2,
        help="Dos fichadas del mismo tipo dentro de esta cantidad de minutos cuentan como una sola.",
    )
    max_shift_hours = fields.Float(
        string="Máximo de horas por fichada", default=16.0,
        help="Una salida que llega más de estas horas después de la entrada no se toma como su par: la "
        "entrada queda sin salida y la salida sin entrada.",
    )
    last_log_id = fields.Integer(
        string="Último Logid importado", readonly=True, copy=False,
        help="La próxima sincronización trae las filas con Logid mayor.",
    )
    last_sync = fields.Datetime(string="Última sincronización", readonly=True, copy=False)
    last_error = fields.Text(string="Último error", readonly=True, copy=False)
    punch_count = fields.Integer(string="Fichadas", compute="_compute_punch_count")
    unmatched_count = fields.Integer(string="Sin vincular", compute="_compute_punch_count")

    _batch_size_positive = models.Constraint("CHECK(batch_size > 0)", "El lote debe tener al menos una fila.")

    @api.constrains("db_schema", "table_name")
    def _check_identifiers(self):
        """Schema y tabla van interpolados en la consulta: sólo letras, números y guion bajo.

        @throws ValidationError Schema o tabla con otros caracteres.
        """
        for clock in self:
            for value in (clock.db_schema, clock.table_name):
                if not SQL_IDENTIFIER.match(value or ""):
                    raise ValidationError(
                        f"'{value}' no es un nombre válido de schema o tabla (letras, números y guion bajo).")

    def _compute_punch_count(self):
        """Fichadas importadas y cuántas siguen sin empleado."""
        Punch = self.env["hr.attendance.punch"]
        totals = dict(Punch._read_group([("clock_id", "in", self.ids)], ["clock_id"], ["__count"]))
        unmatched = dict(Punch._read_group(
            [("clock_id", "in", self.ids), ("state", "=", "unmatched")], ["clock_id"], ["__count"]))
        for clock in self:
            clock.punch_count = totals.get(clock, 0)
            clock.unmatched_count = unmatched.get(clock, 0)

    # ------------------------------------------------------------------
    # Conexión
    # ------------------------------------------------------------------
    def _connect(self):
        """Abre la conexión a MSSQL.

        @return Conexión `pymssql`.
        @throws UserError Falta `pymssql` o la contraseña.
        """
        self.ensure_one()
        try:
            import pymssql  # noqa: PLC0415
        except ImportError as error:
            raise UserError("Falta la librería pymssql en el servidor de Odoo.") from error
        password = self.sudo().password
        if not password:
            raise UserError(f"El reloj '{self.name}' no tiene contraseña cargada.")
        return pymssql.connect(
            server=self.host, port=str(self.port), user=self.username, password=password,
            database=self.database, timeout=60, login_timeout=10,
        )

    def _fetch_rows(self, after_id, limit):
        """Trae del reloj las filas siguientes a un `Logid`.

        @param after_id Último `Logid` ya importado.
        @param limit Máximo de filas.
        @return Lista de dict con `Logid`, `Userid`, `CheckTime` (hora local, sin zona) y `CheckType`,
                ordenada por `Logid`.
        """
        self.ensure_one()
        query = (
            f"SELECT TOP ({int(limit)}) Logid, Userid, CheckTime, CheckType "
            f"FROM [{self.db_schema}].[{self.table_name}] WHERE Logid > %s"
        )
        params = [after_id]
        if self.sync_from:
            query += " AND CheckTime >= %s"
            params.append(datetime.combine(self.sync_from, time.min))
        query += " ORDER BY Logid"
        connection = self._connect()
        try:
            cursor = connection.cursor(as_dict=True)
            cursor.execute(query, tuple(params))
            return cursor.fetchall()
        finally:
            connection.close()

    def action_test_connection(self):
        """Prueba la conexión y avisa el resultado."""
        self.ensure_one()
        try:
            self._connect().close()
        except UserError:
            raise
        except Exception as error:  # noqa: BLE001 - se muestra al usuario cualquier error del driver
            raise UserError(f"No se pudo conectar a {self.host}/{self.database}: {error}") from error
        return self._notify("Conexión correcta", f"Se conectó a {self.host}/{self.database}.")

    # ------------------------------------------------------------------
    # Sincronización
    # ------------------------------------------------------------------
    def _import_rows(self, rows):
        """Guarda las filas del reloj como fichadas crudas.

        Las que ya están importadas (mismo `Logid`) se saltean. El empleado se busca por legajo dentro
        de la empresa del reloj; sin empleado, la fichada queda *sin vincular*.

        @param rows Filas como las devuelve `_fetch_rows`.
        @return hr.attendance.punch creadas.
        """
        self.ensure_one()
        Punch = self.env["hr.attendance.punch"].sudo()
        tz = pytz.timezone(self.tz)
        log_ids = [row["Logid"] for row in rows if row.get("Logid")]
        known = set(Punch.search([("clock_id", "=", self.id), ("log_id", "in", log_ids)]).mapped("log_id"))
        vals_list = []
        for row in rows:
            log_id, check_time = row.get("Logid"), row.get("CheckTime")
            if not log_id or not check_time or log_id in known:
                continue
            known.add(log_id)
            # Hora ambigua o inexistente por un cambio de hora: se toma la hora estándar.
            local = tz.localize(check_time.replace(microsecond=0), is_dst=False)
            raw_type = "" if row.get("CheckType") is None else str(row["CheckType"]).strip()
            vals_list.append({
                "clock_id": self.id,
                "log_id": log_id,
                "device_user": str(row.get("Userid") or "").strip(),
                "timestamp": local.astimezone(pytz.utc).replace(tzinfo=None),
                "punch_type": CHECK_TYPES.get(raw_type, "other"),
                "raw_type": raw_type,
                "state": "unmatched",
            })
        punches = Punch.create(vals_list)
        punches._match_employees()
        return punches

    def _sync(self):
        """Importa y procesa todo lo pendiente del reloj, lote por lote.

        Dentro de un cron confirma cada lote (`_commit_progress`), así una falla a mitad de camino no
        pierde lo ya importado.

        @return Cantidad de fichadas nuevas.
        """
        self.ensure_one()
        Punch = self.env["hr.attendance.punch"].sudo()
        in_cron = bool(self.env.context.get("ir_cron_progress_id"))
        # Legajos cargados desde la última vez: sus fichadas viejas dejan de estar sin vincular.
        Punch.search([("clock_id", "=", self.id), ("state", "=", "unmatched")])._match_employees()
        Punch.search([("clock_id", "=", self.id), ("state", "=", "pending")])._process()
        total = 0
        while True:
            rows = self._fetch_rows(self.last_log_id, self.batch_size)
            if not rows:
                break
            punches = self._import_rows(rows)
            punches._process()
            total += len(punches)
            self.sudo().last_log_id = max(row["Logid"] for row in rows if row.get("Logid"))
            if in_cron:
                self.env["ir.cron"]._commit_progress(len(rows))
            if len(rows) < self.batch_size:
                break
        self.sudo().write({"last_sync": fields.Datetime.now(), "last_error": False})
        _logger.info("Reloj %s: %s fichadas nuevas, último Logid %s", self.name, total, self.last_log_id)
        return total

    def action_sync(self):
        """Sincroniza ahora. A diferencia del cron, un error se muestra al usuario."""
        self.ensure_one()
        try:
            total = self._sync()
        except UserError:
            raise
        except Exception as error:  # noqa: BLE001
            _logger.exception("Reloj %s: falló la sincronización", self.name)
            raise UserError(f"Falló la sincronización de '{self.name}': {error}") from error
        return self._notify("Sincronización terminada", f"{total} fichadas nuevas.")

    @api.model
    def _cron_sync(self):
        """Sincroniza todos los relojes activos. El error de uno queda en su ficha y no frena al resto."""
        for clock in self.search([]):
            try:
                clock._sync()
            except Exception as error:  # noqa: BLE001
                _logger.exception("Reloj %s: falló la sincronización", clock.name)
                self.env.cr.rollback()
                clock.sudo().last_error = f"{fields.Datetime.now()}: {error}"
            self.env["ir.cron"]._commit_progress()

    def action_view_punches(self):
        """Abre las fichadas crudas del reloj."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "hr_crucianelli_attendance.hr_attendance_punch_action")
        action["domain"] = [("clock_id", "=", self.id)]
        return action

    @api.model
    def _notify(self, title, message):
        """@return Acción cliente que muestra un aviso verde."""
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"title": title, "message": message, "type": "success", "sticky": False},
        }
