"""@file
Empleado en el control de fichadas: quién se controla y acceso a sus días.
"""
from odoo import api, fields, models


class HrEmployee(models.Model):
    """Empleado con la marca de exceptuado y el contador de días irregulares."""

    _inherit = "hr.employee"

    attendance_control_exempt = fields.Boolean(
        string="No controlar fichadas",
        tracking=True,
        groups="hr.group_hr_user",
        help="Marcar para quien no ficha (por ejemplo, Dirección): no se le generan ausencias ni "
        "irregularidades.",
    )
    attendance_irregular_count = fields.Integer(
        string="Días irregulares",
        compute="_compute_attendance_irregular_count",
        groups="hr_attendance.group_hr_attendance_officer",
    )

    def _compute_attendance_irregular_count(self):
        """Días con irregularidades sin regularizar."""
        groups = self.env["hr.attendance.day"]._read_group(
            [("employee_id", "in", self.ids), ("state", "=", "irregular")],
            ["employee_id"],
            ["__count"],
        )
        counts = {employee.id: count for employee, count in groups}
        for employee in self:
            employee.attendance_irregular_count = counts.get(employee.id, 0)

    @api.model
    def _attendance_control_domain(self):
        """Empleados a los que se les controlan las fichadas: con legajo y sin la marca de exceptuado.

        @return Dominio sobre `hr.employee`.
        """
        return [("legajo", "!=", 0), ("attendance_control_exempt", "=", False)]

    def _is_attendance_controlled(self):
        """@return True si al empleado se le controlan las fichadas."""
        self.ensure_one()
        return bool(self.legajo) and not self.attendance_control_exempt

    def action_open_attendance_days(self):
        """Abre el control de fichadas del empleado."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "hr_crucianelli_attendance.hr_attendance_day_action_all")
        action["domain"] = [("employee_id", "=", self.id)]
        action["context"] = {"search_default_irregular": 1}
        return action
