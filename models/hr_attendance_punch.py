"""@file
Fichada cruda del reloj y su paso a Asistencias (`hr.attendance`).

La fichada cruda es el registro de auditoría: se guarda tal como vino y nadie la edita. A partir de
ellas se arman las asistencias: una entrada abre una asistencia y la salida siguiente la cierra, así
un turno que cruza la medianoche queda en una sola asistencia. Cuando falta una de las dos, la
asistencia se cierra *técnicamente* (dura un segundo) y queda marcada, para que RR. HH. cargue la hora
que falta: nunca se inventan horas trabajadas.
"""
import logging
from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

## Duración de una asistencia cerrada técnicamente (mismo criterio que las técnicas de `hr_attendance`).
TECHNICAL_DURATION = timedelta(seconds=1)


class HrAttendancePunch(models.Model):
    """Una fila de la tabla del reloj."""

    _name = "hr.attendance.punch"
    _description = "Fichada del reloj"
    _order = "timestamp desc, id desc"
    _rec_name = "timestamp"

    clock_id = fields.Many2one("hr.attendance.clock", string="Reloj", required=True, ondelete="restrict", index=True)
    company_id = fields.Many2one(related="clock_id.company_id", store=True)
    log_id = fields.Integer(string="Logid", required=True, help="Identificador de la fila en el reloj.")
    device_user = fields.Char(string="Legajo en el reloj", index=True)
    employee_id = fields.Many2one("hr.employee", string="Empleado", index=True, ondelete="set null")
    timestamp = fields.Datetime(string="Fecha y hora", required=True, index=True)
    punch_type = fields.Selection(
        [("in", "Entrada"), ("out", "Salida"), ("other", "Otro")], string="Tipo", required=True)
    raw_type = fields.Char(string="Tipo en el reloj")
    state = fields.Selection(
        [
            ("unmatched", "Sin vincular"),
            ("pending", "Pendiente"),
            ("done", "Procesada"),
            ("ignored", "Ignorada"),
            ("review", "A revisar"),
        ],
        string="Estado", required=True, default="unmatched", index=True,
        help="Sin vincular: no hay empleado con ese legajo en la empresa del reloj.\n"
        "Ignorada: duplicada o de un tipo que no es entrada ni salida.\n"
        "A revisar: no se pudo pasar a Asistencias (llegó fuera de orden o choca con una asistencia "
        "cargada a mano); hay que corregir la asistencia a mano.",
    )
    note = fields.Char(string="Detalle")
    attendance_id = fields.Many2one("hr.attendance", string="Asistencia", ondelete="set null", index=True)

    _clock_log_uniq = models.Constraint(
        "UNIQUE(clock_id, log_id)", "Esa fila del reloj ya está importada.")

    def write(self, vals):
        """Las fichadas no se editan: sólo el proceso (con sudo) cambia su estado y sus vínculos.

        @throws UserError Se intenta cambiar un dato que vino del reloj.
        """
        locked = {"clock_id", "log_id", "device_user", "timestamp", "punch_type", "raw_type"}
        if locked & set(vals):
            raise UserError("Las fichadas del reloj no se modifican. Corregí la asistencia.")
        return super().write(vals)

    # ------------------------------------------------------------------
    # Vinculación con el empleado
    # ------------------------------------------------------------------
    def _match_employees(self):
        """Busca el empleado de las fichadas sin vincular, por legajo dentro de la empresa del reloj.

        Sólo cuentan los empleados activos: es la misma unicidad que tiene el legajo en `hr_crucianelli`.
        Las que encuentran empleado pasan a *pendiente*.
        """
        for company, punches in self.filtered(lambda p: p.state == "unmatched").grouped("company_id").items():
            legajos = {int(user) for user in punches.mapped("device_user") if user and user.isdigit()} - {0}
            if not legajos:
                continue
            employees = self.env["hr.employee"].sudo().search(
                [("company_id", "=", company.id), ("legajo", "in", list(legajos))])
            by_legajo = {str(employee.legajo): employee for employee in employees}
            for user, group in punches.grouped("device_user").items():
                employee = by_legajo.get(str(int(user))) if user and user.isdigit() else None
                if employee:
                    group.write({"employee_id": employee.id, "state": "pending"})

    def action_match_employees(self):
        """Reintenta vincular y procesar (botón de la lista)."""
        self._match_employees()
        self.filtered(lambda p: p.state == "pending")._process()

    # ------------------------------------------------------------------
    # Paso a Asistencias
    # ------------------------------------------------------------------
    def _process(self):
        """Pasa las fichadas pendientes a Asistencias, en orden cronológico por empleado.

        Cada fichada va en su propio savepoint: si la asistencia no se puede crear (choca con otra
        cargada a mano), la fichada queda *a revisar* con el motivo y sigue la próxima.
        """
        pending = self.filtered(lambda p: p.state == "pending" and p.employee_id)
        for employee, punches in pending.grouped("employee_id").items():
            for punch in punches.sorted(lambda p: (p.timestamp, p.log_id)):
                try:
                    with self.env.cr.savepoint():
                        punch._process_one(employee)
                except ValidationError as error:
                    punch.write({"state": "review", "note": str(error.args[0])[:200]})

    def _process_one(self, employee):
        """Aplica una fichada a las asistencias del empleado.

        @param employee Empleado de la fichada.
        """
        self.ensure_one()
        Attendance = self.env["hr.attendance"].sudo()
        clock = self.clock_id
        if self.punch_type == "other":
            return self.write({"state": "ignored", "note": "Tipo de fichada que no es entrada ni salida"})

        last = Attendance.search([("employee_id", "=", employee.id)], order="check_in desc", limit=1)
        if last and self.timestamp < (last.check_out or last.check_in):
            return self.write({
                "state": "review",
                "note": "Llegó fuera de orden: ya hay asistencias posteriores",
            })

        window = timedelta(minutes=clock.duplicate_window)
        open_attendance = last if last and not last.check_out else Attendance
        if self.punch_type == "in":
            if open_attendance:
                if self.timestamp - open_attendance.check_in <= window:
                    return self._ignore_duplicate(open_attendance)
                open_attendance._close_missing_check_out()
            attendance = Attendance.create({
                "employee_id": employee.id,
                "check_in": self.timestamp,
                "in_mode": "clock",
                "punch_in_id": self.id,
            })
        else:
            if not open_attendance and last and not last.missing_check_out \
                    and last.out_mode == "clock" and self.timestamp - last.check_out <= window:
                return self._ignore_duplicate(last)
            max_shift = timedelta(hours=clock.max_shift_hours)
            if open_attendance and self.timestamp - open_attendance.check_in > max_shift:
                open_attendance._close_missing_check_out()
                open_attendance = Attendance
            if open_attendance:
                attendance = open_attendance
                attendance.with_context(attendance_clock=True).write({
                    "check_out": self.timestamp,
                    "out_mode": "clock",
                    "punch_out_id": self.id,
                })
            else:
                attendance = Attendance.create({
                    "employee_id": employee.id,
                    "check_in": self.timestamp - TECHNICAL_DURATION,
                    "check_out": self.timestamp,
                    "in_mode": "technical",
                    "out_mode": "clock",
                    "punch_out_id": self.id,
                    "missing_check_in": True,
                })
        return self.write({"state": "done", "attendance_id": attendance.id, "note": False})

    def _ignore_duplicate(self, attendance):
        """Marca la fichada como repetida de otra ya tomada."""
        return self.write({"state": "ignored", "attendance_id": attendance.id, "note": "Fichada duplicada"})
