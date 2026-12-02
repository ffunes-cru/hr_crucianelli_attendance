"""@file
Base de los tests: un reloj, un horario de día y uno de noche, y empleados con legajo de prueba.
"""
from datetime import datetime, timedelta

import pytz

from odoo.tests import TransactionCase

TZ = "America/Argentina/Cordoba"
## Lunes de la semana de prueba (ya pasada: todos sus turnos están terminados).
MONDAY = datetime(2026, 11, 2)


def local(day, hour, minute=0):
    """@return Hora local (sin zona) del día `day` de la semana de prueba (0 = lunes)."""
    return MONDAY + timedelta(days=day, hours=hour, minutes=minute)


def utc(day, hour, minute=0):
    """@return La misma hora local convertida a UTC sin zona, como la guarda Odoo."""
    return pytz.timezone(TZ).localize(local(day, hour, minute)).astimezone(pytz.utc).replace(tzinfo=None)


class AttendanceControlCase(TransactionCase):
    """Empleado de día (8 a 12 y 13 a 17, lunes a viernes) y de noche (22 a 6)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        Calendar = cls.env["resource.calendar"]
        cls.day_calendar = Calendar.create({
            "name": "Día 8 a 17",
            "tz": TZ,
            "attendance_tolerance_in": 5,
            "attendance_tolerance_out": 5,
            "attendance_ids": [
                (0, 0, {"name": f"{period} {day}", "dayofweek": str(day), "hour_from": start,
                        "hour_to": stop, "day_period": period})
                for day in range(5)
                for period, start, stop in (("morning", 8, 12), ("lunch", 12, 13), ("afternoon", 13, 17))
            ],
        })
        cls.night_calendar = Calendar.create({
            "name": "Noche 22 a 6",
            "tz": TZ,
            "attendance_tolerance_in": 5,
            "attendance_tolerance_out": 5,
            "attendance_ids": [
                (0, 0, vals)
                for day in range(5)
                for vals in (
                    {"name": f"noche {day}", "dayofweek": str(day), "hour_from": 22, "hour_to": 24,
                     "day_period": "afternoon"},
                    {"name": f"madrugada {day + 1}", "dayofweek": str(day + 1), "hour_from": 0, "hour_to": 6,
                     "day_period": "morning"},
                )
            ],
        })
        cls.company.resource_calendar_id = cls.day_calendar
        cls.department = cls.env["hr.department"].create({"name": "Producción"})
        cls.other_department = cls.env["hr.department"].create({"name": "Calidad"})
        cls.employee = cls.env["hr.employee"].create({
            "name": "Empleado Día", "legajo": 100, "tz": TZ,
            "resource_calendar_id": cls.day_calendar.id, "department_id": cls.department.id,
        })
        cls.night_employee = cls.env["hr.employee"].create({
            "name": "Empleado Noche", "legajo": 200, "tz": TZ,
            "resource_calendar_id": cls.night_calendar.id, "department_id": cls.other_department.id,
        })
        cls.clock = cls.env["hr.attendance.clock"].create({
            "name": "Reloj de prueba", "host": "mssql.invalid", "database": "HORARIOS",
            "username": "odoo", "password": "x", "tz": TZ,
        })
        cls.Day = cls.env["hr.attendance.day"]
        cls.Punch = cls.env["hr.attendance.punch"]
        cls.log_id = 0

    @classmethod
    def row(cls, legajo, when, check_type):
        """@return Una fila como la devuelve el reloj. `check_type`: 0 entrada, 1 salida."""
        cls.log_id += 1
        return {"Logid": cls.log_id, "Userid": str(legajo), "CheckTime": when, "CheckType": check_type}

    def punch(self, *rows):
        """Importa y procesa filas del reloj.

        @return hr.attendance.punch creadas.
        """
        punches = self.clock._import_rows(list(rows))
        punches._process()
        return punches

    def day_of(self, employee, day):
        """@return El día de control del empleado en el día `day` de la semana de prueba."""
        return self.Day.search([("employee_id", "=", employee.id), ("date", "=", local(day, 0).date())])

    def codes(self, day):
        """@return {tipo de irregularidad: minutos} del día."""
        return {line.type: line.minutes for line in day.line_ids}
