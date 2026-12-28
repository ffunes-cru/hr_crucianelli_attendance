"""@file
Consulta de novedades y fichadas: en una sola lista, cuántas veces no fichó, llegó tarde o tuvo una novedad cada
persona. Es una vista de SQL: no guarda nada, lee las asistencias, los días de control y las novedades.
"""
from odoo import fields, models, tools


class HrAttendanceEventReport(models.Model):
    """Un hecho de una persona: un día que no fichó, una llegada tarde o una novedad aprobada."""

    _name = "hr.attendance.event.report"
    _description = "Novedades y fichadas"
    _auto = False
    _order = "date desc, employee_id"
    _rec_name = "employee_id"

    employee_id = fields.Many2one("hr.employee", string="Persona", readonly=True)
    legajo = fields.Integer(string="Legajo", readonly=True, aggregator=False)
    department_id = fields.Many2one("hr.department", string="Sector", readonly=True)
    company_id = fields.Many2one("res.company", string="Empresa", readonly=True)
    kind = fields.Selection(
        [("missed_punch", "No fichó"), ("late", "Llegada tarde"), ("leave", "Novedad")], string="Qué pasó",
        readonly=True)
    leave_type_id = fields.Many2one("hr.leave.type", string="Tipo de novedad", readonly=True)
    date = fields.Date(string="Fecha", readonly=True, help="En una novedad, el primer día.")
    date_to = fields.Date(string="Hasta", readonly=True)
    days = fields.Float(string="Días de novedad", readonly=True)
    attendance_id = fields.Many2one("hr.attendance", string="Asistencia", readonly=True)
    day_id = fields.Many2one("hr.attendance.day", string="Día de control", readonly=True)
    leave_id = fields.Many2one("hr.leave", string="Novedad cargada", readonly=True)

    def init(self):
        """Crea la vista. «No fichó» cuenta días, no fichadas: si faltaron la entrada y la salida, es una vez."""
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE VIEW hr_attendance_event_report AS (
                SELECT row_number() OVER (ORDER BY event.date, event.employee_id, event.kind,
                                                   event.leave_id, event.attendance_id, event.day_id) AS id,
                       event.*, employee.legajo, employee.company_id, version.department_id
                  FROM (
                    SELECT 'missed_punch' AS kind, missed.employee_id, missed.date, missed.date AS date_to,
                           0::float AS days, NULL::integer AS leave_type_id, MIN(missed.id) AS attendance_id,
                           MIN(missed.control_day_id) AS day_id, NULL::integer AS leave_id
                      FROM (
                        SELECT attendance.id, attendance.employee_id, attendance.control_day_id,
                               COALESCE(day.date, (attendance.check_in AT TIME ZONE 'UTC'
                                   AT TIME ZONE COALESCE(resource.tz, 'UTC'))::date) AS date
                          FROM hr_attendance attendance
                          JOIN hr_employee employee ON employee.id = attendance.employee_id
                          JOIN resource_resource resource ON resource.id = employee.resource_id
                     LEFT JOIN hr_attendance_day day ON day.id = attendance.control_day_id
                         WHERE attendance.missed_punch
                      ) missed
                  GROUP BY missed.employee_id, missed.date
                 UNION ALL
                    SELECT 'late', line.employee_id, line.date, line.date, 0, NULL, NULL, line.day_id, NULL
                      FROM hr_attendance_day_line line
                     WHERE line.type = 'late_in'
                 UNION ALL
                    SELECT 'leave', leave.employee_id, leave.request_date_from,
                           COALESCE(leave.request_date_to, leave.request_date_from), leave.number_of_days,
                           leave.holiday_status_id, NULL, NULL, leave.id
                      FROM hr_leave leave
                     WHERE leave.state = 'validate'
                  ) event
                  JOIN hr_employee employee ON employee.id = event.employee_id
             LEFT JOIN hr_version version ON version.id = employee.current_version_id
            )
        """)

    def action_open_origin(self):
        """@return Acción que abre el registro del que sale la fila."""
        self.ensure_one()
        origin = self.leave_id or self.attendance_id or self.day_id
        return {
            "type": "ir.actions.act_window", "res_model": origin._name, "res_id": origin.id, "view_mode": "form"}
