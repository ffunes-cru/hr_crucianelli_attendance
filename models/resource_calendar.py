"""@file
Tolerancias de fichada de cada horario de trabajo.
"""
from odoo import fields, models


class ResourceCalendar(models.Model):
    """Horario con los minutos de tolerancia para llegar tarde y para irse antes."""

    _inherit = "resource.calendar"

    attendance_tolerance_in = fields.Integer(
        string="Tolerancia de entrada (min)",
        default=0,
        help="Minutos que se puede llegar después del inicio del turno sin que cuente como llegada tarde.",
    )
    attendance_tolerance_out = fields.Integer(
        string="Tolerancia de salida (min)",
        default=0,
        help="Minutos que se puede salir antes del fin del turno sin que cuente como salida anticipada. "
        "También es el mínimo para que una salida intermedia cuente.",
    )

    _attendance_tolerance_positive = models.Constraint(
        "CHECK(attendance_tolerance_in >= 0 AND attendance_tolerance_out >= 0)",
        "Las tolerancias de fichada no pueden ser negativas.",
    )
