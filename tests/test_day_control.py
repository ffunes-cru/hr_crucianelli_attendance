"""@file
Tests del día de control: irregularidades contra el turno esperado, ausencias, regularización y
acceso por sector.
"""
from datetime import timedelta

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import AttendanceControlCase, local, utc


@tagged("post_install", "-at_install")
class TestDayControl(AttendanceControlCase):
    """Evaluación del día de control."""

    def _work(self, day, *times, legajo=100):
        """Ficha entrada y salida alternadas en el día `day`: `times` son (hora, minuto)."""
        self.punch(*[
            self.row(legajo, local(day, hour, minute), index % 2) for index, (hour, minute) in enumerate(times)])

    def test_dia_normal(self):
        self._work(0, (7, 58), (17, 2))
        day = self.day_of(self.employee, 0)
        self.assertEqual(day.state, "ok")
        self.assertFalse(day.line_ids)
        self.assertEqual((day.expected_start, day.expected_end), (utc(0, 8), utc(0, 17)))
        self.assertEqual(day.expected_hours, 8.0)
        self.assertEqual(day.first_check_in, utc(0, 7, 58))

    def test_tolerancia(self):
        self._work(0, (8, 5), (16, 55))
        self.assertEqual(self.day_of(self.employee, 0).state, "ok")

    def test_llegada_tarde_y_salida_anticipada(self):
        self._work(0, (8, 20), (16, 30))
        day = self.day_of(self.employee, 0)
        self.assertEqual(day.state, "irregular")
        self.assertEqual(self.codes(day), {"late_in": 20, "early_out": 30})

    def test_salida_al_almuerzo_no_es_irregular(self):
        self._work(0, (8, 0), (12, 0), (13, 0), (17, 0))
        self.assertEqual(self.day_of(self.employee, 0).state, "ok")

    def test_salida_intermedia(self):
        self._work(0, (8, 0), (10, 0), (10, 40), (17, 0))
        self.assertEqual(self.codes(self.day_of(self.employee, 0)), {"mid_exit": 40})

    def test_salida_intermedia_descuenta_el_almuerzo(self):
        self._work(0, (8, 0), (11, 30), (13, 20), (17, 0))
        self.assertEqual(self.codes(self.day_of(self.employee, 0)), {"mid_exit": 50})

    def test_dia_no_laborable(self):
        self._work(5, (8, 0), (12, 0))
        self.assertEqual(self.codes(self.day_of(self.employee, 5)), {"rest_day_work": 240})

    def test_falta_la_salida_y_se_corrige_a_mano(self):
        self._work(0, (8, 0))
        self._work(1, (8, 0), (17, 0))
        day = self.day_of(self.employee, 0)
        self.assertEqual(self.codes(day), {"missing_out": 0})
        day.attendance_ids.check_out = utc(0, 17)
        self.assertFalse(day.attendance_ids.missing_check_out)
        self.assertEqual(day.state, "ok")
        self.assertEqual(day.worked_hours, 8.0)

    def test_falta_la_entrada(self):
        self.punch(self.row(100, local(0, 17), 1))
        self.assertEqual(self.codes(self.day_of(self.employee, 0)), {"missing_in": 0})

    def test_turno_noche_va_al_dia_en_que_empieza(self):
        self._work(0, (21, 55), legajo=200)
        self.punch(self.row(200, local(1, 6, 5), 1))
        day = self.day_of(self.night_employee, 0)
        self.assertEqual(day.state, "ok")
        self.assertEqual((day.expected_start, day.expected_end), (utc(0, 22), utc(1, 6)))
        self.assertFalse(self.day_of(self.night_employee, 1))

    def test_reingreso_de_madrugada_es_del_mismo_turno(self):
        self.punch(
            self.row(200, local(0, 22), 0), self.row(200, local(1, 2), 1),
            self.row(200, local(1, 2, 20), 0), self.row(200, local(1, 6), 1))
        day = self.day_of(self.night_employee, 0)
        self.assertEqual(len(day.attendance_ids), 2)
        self.assertEqual(self.codes(day), {"mid_exit": 20})
        self.assertFalse(self.day_of(self.night_employee, 1))

    def test_ausencias(self):
        self.company.attendance_control_start = local(0, 0).date()
        exempt = self.env["hr.employee"].create({
            "name": "Exceptuado", "legajo": 300, "attendance_control_exempt": True,
            "resource_calendar_id": self.day_calendar.id})
        no_legajo = self.env["hr.employee"].create({
            "name": "Sin legajo", "resource_calendar_id": self.day_calendar.id})
        self._work(1, (8, 0), (17, 0))
        created = self.Day._create_absences(today=local(2, 0).date())
        mine = created.filtered(lambda d: d.employee_id == self.employee)
        self.assertEqual(sorted(mine.mapped("date")), [local(0, 0).date(), local(2, 0).date()])
        self.assertEqual(self.codes(mine[0]), {"absence": 480})
        # Sólo se miran los empleados del test: la base puede tener otros controlados.
        ours = self.employee | self.night_employee | exempt | no_legajo
        self.assertEqual(created.employee_id & ours, self.employee | self.night_employee)
        self.assertFalse(self.day_of(exempt, 0))
        # No se repiten al volver a correr.
        self.assertFalse(self.Day._create_absences(today=local(2, 0).date()))

    def test_sin_fecha_de_inicio_no_hay_ausencias(self):
        self.assertFalse(self.Day._create_absences(today=local(2, 0).date()))

    def test_licencia_borra_la_ausencia(self):
        self.company.attendance_control_start = local(0, 0).date()
        self.Day._create_absences(today=local(0, 0).date())
        day = self.day_of(self.employee, 0)
        self.assertEqual(day.state, "irregular")
        self.env["resource.calendar.leaves"].create({
            "name": "Licencia", "calendar_id": self.day_calendar.id,
            "resource_id": self.employee.resource_id.id,
            "date_from": utc(0, 0), "date_to": utc(0, 23, 59), "time_type": "leave",
        })
        day.action_reevaluate()
        self.assertFalse(day.exists())

    def test_regularizar(self):
        self._work(0, (8, 20), (17, 0))
        day = self.day_of(self.employee, 0)
        with self.assertRaises(UserError):
            day.action_justify()
        day.reason_id = self.env.ref("hr_crucianelli_attendance.reason_authorized")
        day.action_justify()
        self.assertEqual((day.state, day.justification), ("regularized", "justified"))
        self.assertEqual(day.regularized_by, self.env.user)
        with self.assertRaises(UserError):
            day.action_unjustify()
        day.action_reset()
        self.assertEqual((day.state, day.justification), ("irregular", False))
        day.action_unjustify()
        self.assertEqual(day.justification, "unjustified")

    def test_regularizado_se_mantiene_si_no_cambia_la_irregularidad(self):
        self._work(0, (8, 20), (17, 0))
        day = self.day_of(self.employee, 0)
        day.action_unjustify()
        day._evaluate()
        self.assertEqual(day.state, "regularized")
        day.attendance_ids.check_in = utc(0, 8)
        self.assertEqual(day.state, "ok")
        self.assertFalse(day.justification)

    def test_asistencia_que_cambia_de_dia(self):
        self._work(0, (8, 0), (17, 0))
        attendance = self.day_of(self.employee, 0).attendance_ids
        attendance.write({"check_in": utc(1, 8), "check_out": utc(1, 17)})
        self.assertFalse(self.day_of(self.employee, 0))
        self.assertEqual(self.day_of(self.employee, 1).attendance_ids, attendance)
        # Con control de ausencias, el día que se queda sin asistencia pasa a ser una ausencia.
        self.company.attendance_control_start = local(0, 0).date()
        attendance.write({"check_in": utc(2, 8), "check_out": utc(2, 17)})
        self.assertEqual(self.codes(self.day_of(self.employee, 1)), {"absence": 480})

    def test_borrar_la_asistencia(self):
        self._work(5, (8, 0), (12, 0))
        day = self.day_of(self.employee, 5)
        day.attendance_ids.unlink()
        self.assertFalse(day.exists())

    def test_empleado_sin_legajo_no_se_controla(self):
        nobody = self.env["hr.employee"].create({"name": "Sin legajo", "resource_calendar_id": self.day_calendar.id})
        self.env["hr.attendance"].create({
            "employee_id": nobody.id, "check_in": utc(0, 9), "check_out": utc(0, 17)})
        self.assertFalse(self.Day.search([("employee_id", "=", nobody.id)]))

    def test_asistencia_abierta_reciente_queda_en_curso(self):
        now = self.env.cr.now().replace(microsecond=0)
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id, "check_in": now - timedelta(minutes=1)})
        self.assertNotIn("missing_out", self.codes(attendance.control_day_id))
        self.assertNotIn("early_out", self.codes(attendance.control_day_id))

    def test_salida_normal_conserva_su_modo(self):
        """Sólo la asistencia marcada como faltante pasa a manual al corregirla."""
        attendance = self.env["hr.attendance"].create({
            "employee_id": self.employee.id, "check_in": utc(0, 8), "in_mode": "kiosk"})
        attendance.write({"check_out": utc(0, 17), "out_mode": "kiosk"})
        self.assertEqual((attendance.in_mode, attendance.out_mode), ("kiosk", "kiosk"))

    def test_acceso_por_sector(self):
        self._work(0, (8, 20), (17, 0))
        self._work(0, (22, 30), legajo=200)
        responsable = new_test_user(
            self.env, login="responsable_fichadas", groups="hr_crucianelli.group_sector_manager")
        responsable.hr_sector_ids = self.department
        visible = self.Day.with_user(responsable).search([])
        self.assertEqual(visible.employee_id, self.employee)
        with self.assertRaises(AccessError):
            visible.note = "no puede"
        rrhh = new_test_user(
            self.env, login="rrhh_fichadas", groups="hr_attendance.group_hr_attendance_user")
        days = self.Day.with_user(rrhh).search([("employee_id", "in", (self.employee | self.night_employee).ids)])
        self.assertEqual(len(days), 2)
        days.filtered(lambda d: d.employee_id == self.employee).action_unjustify()
