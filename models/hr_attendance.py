"""@file
Asistencia con su origen en el reloj y su día de control.

Toda asistencia (del reloj, del kiosco o cargada a mano) de un empleado controlado pertenece a un día
de control (`hr.attendance.day`), que se vuelve a evaluar cada vez que la asistencia cambia.
"""
from odoo import api, fields, models

from .hr_attendance_punch import TECHNICAL_DURATION


class HrAttendance(models.Model):
    """Asistencia con las fichadas que la originaron y las marcas de fichada faltante."""

    _inherit = "hr.attendance"

    in_mode = fields.Selection(selection_add=[("clock", "Reloj")], ondelete={"clock": "set default"})
    out_mode = fields.Selection(selection_add=[("clock", "Reloj")], ondelete={"clock": "set default"})
    punch_in_id = fields.Many2one("hr.attendance.punch", string="Fichada de entrada", readonly=True, copy=False)
    punch_out_id = fields.Many2one("hr.attendance.punch", string="Fichada de salida", readonly=True, copy=False)
    missing_check_in = fields.Boolean(
        string="Falta la entrada", readonly=True, tracking=True, copy=False,
        help="El reloj registró la salida pero no la entrada. Al cargar la hora de entrada se desmarca.",
    )
    missing_check_out = fields.Boolean(
        string="Falta la salida", readonly=True, tracking=True, copy=False,
        help="El reloj registró la entrada pero no la salida. Al cargar la hora de salida se desmarca.",
    )
    missed_punch = fields.Boolean(
        string="No fichó", tracking=True, copy=False,
        help="La persona vino y no registró la entrada, la salida o ninguna. Se marca solo cuando al reloj le falta "
        "una fichada, y queda marcado al corregir la hora. Desmarcalo si no fue la persona (por ejemplo, una falla "
        "del reloj).",
    )
    control_day_id = fields.Many2one(
        "hr.attendance.day", string="Día de control", readonly=True, index=True, ondelete="set null", copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        """Asigna el día de control y lo evalúa. Una fichada faltante queda anotada en «No fichó»."""
        attendances = super().create([self._with_missed_punch(vals) for vals in vals_list])
        attendances._control_refresh()
        return attendances

    def write(self, vals):
        """Cargar a mano la hora que faltaba desmarca la falta; cualquier cambio de horario reevalúa
        el día (y el día anterior, si la asistencia cambió de día)."""
        times_changed = bool({"check_in", "check_out", "employee_id"} & set(vals))
        fixed_in = fixed_out = self.browse()
        if times_changed and not self.env.context.get("attendance_clock"):
            if "check_in" in vals:
                fixed_in = self.filtered("missing_check_in")
            if "check_out" in vals:
                fixed_out = self.filtered("missing_check_out")
        previous_days = self.sudo().control_day_id if times_changed else self.env["hr.attendance.day"]
        result = super().write(self._with_missed_punch(vals))
        if fixed_in:
            super(HrAttendance, fixed_in).write({"missing_check_in": False, "in_mode": "manual"})
        if fixed_out:
            super(HrAttendance, fixed_out).write({"missing_check_out": False, "out_mode": "manual"})
        if times_changed:
            self._control_refresh()
            (previous_days - self.sudo().control_day_id)._evaluate()
        return result

    @api.model
    def _with_missed_punch(self, vals):
        """Suma la marca «No fichó» a los valores que avisan una fichada faltante.

        @param vals Valores de una asistencia.
        @return Los valores, con la marca si corresponde.
        """
        if vals.get("missing_check_in") or vals.get("missing_check_out"):
            return dict(vals, missed_punch=True)
        return vals

    def unlink(self):
        """Reevalúa el día que se queda sin la asistencia."""
        days = self.sudo().control_day_id
        result = super().unlink()
        days._evaluate()
        return result

    def _close_missing_check_out(self):
        """Cierra técnicamente una asistencia abierta cuya salida nunca llegó."""
        for attendance in self:
            attendance.with_context(attendance_clock=True).write({
                "check_out": attendance.check_in + TECHNICAL_DURATION,
                "missing_check_out": True,
            })
            # En una escritura aparte: Odoo pasa a "manual" la salida técnica de toda asistencia a la que se le
            # escribe check_out, así que el modo se marca después.
            attendance.write({"out_mode": "technical"})

    def _control_refresh(self):
        """Ubica cada asistencia en su día de control y evalúa los días afectados.

        Corre con sudo: quien ficha desde el kiosco no tiene permisos sobre el control.
        """
        Day = self.env["hr.attendance.day"].sudo()
        days = Day
        for attendance in self.sudo():
            employee = attendance.employee_id
            if not employee._is_attendance_controlled():
                if attendance.control_day_id:
                    days |= attendance.control_day_id
                    attendance.control_day_id = False
                continue
            day = Day._get_or_create(employee, Day._date_for_attendance(attendance))
            if attendance.control_day_id != day:
                days |= attendance.control_day_id
                attendance.control_day_id = day
            days |= day
        days._evaluate()
