"""@file
Novedad que avisa al control de fichadas cuando cambia de estado.
"""
from odoo import models


class HrLeave(models.Model):
    """Novedad cuyos cambios de estado reevalúan los días de control que toca."""

    _inherit = "hr.leave"

    def _validate_leave_request(self):
        """Una novedad recién aprobada (ya con su ausencia en el calendario) cierra las ausencias que cubre."""
        result = super()._validate_leave_request()
        self._attendance_day_refresh()
        return result

    def write(self, vals):
        """Aprobar, rechazar o cancelar una novedad, o moverla de fecha, reevalúa sus días."""
        watched = {"state", "date_from", "date_to", "employee_id"} & set(vals)
        if not watched:
            return super().write(vals)
        Day = self.env["hr.attendance.day"]
        before = [(leave.employee_id, leave.date_from, leave.date_to) for leave in self.sudo()]
        result = super().write(vals)
        self._attendance_day_refresh()
        if watched - {"state"}:
            # Los días del período anterior, que la novedad ya no cubre.
            for (employee, date_from, date_to) in before:
                if employee and date_from and date_to:
                    Day.sudo().search([
                        ("employee_id", "=", employee.id),
                        ("date", ">=", date_from.date()), ("date", "<=", date_to.date()),
                    ])._evaluate()
        return result

    def unlink(self):
        """Borrar una novedad devuelve al control los días que cubría."""
        Day = self.env["hr.attendance.day"].sudo()
        days = Day.browse()
        for leave in self.sudo():
            if leave.employee_id and leave.date_from and leave.date_to:
                days |= Day.search([
                    ("employee_id", "=", leave.employee_id.id),
                    ("date", ">=", leave.date_from.date()), ("date", "<=", leave.date_to.date()),
                ])
        result = super().unlink()
        days.exists().filtered(lambda d: d.state == "regularized" and not d.leave_id and d.has_absence) \
            ._clear_regularization()
        days.exists()._evaluate()
        return result

    def _attendance_day_refresh(self):
        """Reevalúa los días de control de estas novedades, salvo durante una regularización."""
        if not self.env.context.get("attendance_day_regularizing"):
            self.env["hr.attendance.day"]._refresh_for_leaves(self)
