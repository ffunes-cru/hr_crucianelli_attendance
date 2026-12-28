"""@file
Elige el período de la consulta de novedades y fichadas.
"""
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.date_utils import end_of, start_of


class HrAttendanceEventWizard(models.TransientModel):
    """Rango de fechas de la consulta. Propone el mes en curso."""

    _name = "hr.attendance.event.wizard"
    _description = "Período de la consulta de novedades y fichadas"

    date_from = fields.Date(
        string="Desde", required=True, default=lambda self: start_of(fields.Date.context_today(self), "month"))
    date_to = fields.Date(
        string="Hasta", required=True, default=lambda self: end_of(fields.Date.context_today(self), "month"))
    ## Quien solo tiene Asistencias no puede leer los sectores: no ve este filtro.
    department_ids = fields.Many2many(
        "hr.department", string="Sectores", groups="hr.group_hr_user", help="Vacío: todos.")

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        """@throws ValidationError Si el rango está al revés."""
        if any(wizard.date_from > wizard.date_to for wizard in self):
            raise ValidationError(self.env._("La fecha «desde» es posterior a la fecha «hasta»."))

    def action_open(self):
        """Abre la consulta. Una novedad entra si toca el período, aunque haya empezado antes.

        @return Acción de la consulta con el período en el título.
        """
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "hr_crucianelli_attendance.hr_attendance_event_report_action")
        domain = [("date", "<=", self.date_to), ("date_to", ">=", self.date_from)]
        departments = self.sudo().department_ids
        if departments:
            domain.append(("department_id", "child_of", departments.ids))
        action["domain"] = domain
        action["display_name"] = action["name"] = self.env._(
            "Novedades y fichadas del %(desde)s al %(hasta)s",
            desde=self.date_from.strftime("%d/%m/%Y"), hasta=self.date_to.strftime("%d/%m/%Y"))
        return action
