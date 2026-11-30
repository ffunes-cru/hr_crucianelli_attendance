"""@file
Puesta en marcha del control de fichadas por empresa.
"""
from odoo import fields, models


class ResCompany(models.Model):
    """Empresa con la fecha desde la que se controlan las ausencias."""

    _inherit = "res.company"

    attendance_control_start = fields.Date(
        string="Control de ausencias desde",
        help="Desde esta fecha, un día laborable sin fichadas de un empleado con legajo se registra como "
        "ausencia. Vacío: no se generan ausencias (sólo se controlan los días con fichadas).",
    )


class ResConfigSettings(models.TransientModel):
    """Ajustes de Asistencias con la fecha de inicio del control de ausencias."""

    _inherit = "res.config.settings"

    attendance_control_start = fields.Date(related="company_id.attendance_control_start", readonly=False)
