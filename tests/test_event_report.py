"""@file
Tests de «No fichó» y de la consulta que lo cuenta junto con las novedades.
"""
from odoo.tests import Form, new_test_user, tagged

from .common import AttendanceControlCase, local, utc


@tagged("post_install", "-at_install")
class TestEventReport(AttendanceControlCase):
    """Cuántas veces no fichó cada persona, por mes o por rango."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.rrhh = new_test_user(
            cls.env, login="rrhh_consulta",
            groups="hr_attendance.group_hr_attendance_user,hr_holidays.group_hr_holidays_user")
        cls.asistencias = new_test_user(
            cls.env, login="solo_asistencias", groups="hr_attendance.group_hr_attendance_user")
        cls.leave_type = cls.env["hr.leave.type"].create({
            "name": "Trámite inventado", "requires_allocation": False, "leave_validation_type": "no_validation"})

    def _query(self, user, date_from, date_to):
        """Abre la consulta como lo hace la pantalla.

        @return {(persona, qué pasó): cantidad}.
        """
        self.env.flush_all()
        with Form(self.env["hr.attendance.event.wizard"].with_user(user)) as form:
            form.date_from = date_from
            form.date_to = date_to
        action = form.record.action_open()
        groups = self.env[action["res_model"]].with_user(user)._read_group(
            action["domain"] + [("employee_id", "in", (self.employee | self.night_employee).ids)],
            ["employee_id", "kind"], ["__count"])
        return {(employee, kind): count for employee, kind, count in groups}

    def _leave(self, employee, first, last):
        return self.env["hr.leave"].with_context(leave_skip_date_check=True).create({
            "employee_id": employee.id, "holiday_status_id": self.leave_type.id,
            "request_date_from": local(first, 0).date(), "request_date_to": local(last, 0).date()})

    def test_corregir_la_hora_no_borra_que_no_ficho(self):
        self.punch(self.row(100, local(0, 8), 0), self.row(100, local(1, 8), 0), self.row(100, local(1, 17), 1))
        attendance = self.day_of(self.employee, 0).attendance_ids
        self.assertTrue(attendance.missed_punch)
        attendance.with_user(self.rrhh).check_out = utc(0, 17)
        self.assertFalse(attendance.missing_check_out)
        self.assertTrue(attendance.missed_punch)
        self.assertEqual(self.day_of(self.employee, 0).state, "ok")
        self.assertFalse(self.day_of(self.employee, 1).attendance_ids.missed_punch)

    def test_vino_y_no_ficho_nada(self):
        """RR. HH. carga la asistencia a mano: se va la ausencia y queda la constancia."""
        self.company.attendance_control_start = local(0, 0).date()
        day = self.Day.create({"employee_id": self.employee.id, "date": local(0, 0).date()})
        day._evaluate()
        self.assertEqual(self.codes(day), {"absence": 480})
        with Form(self.env["hr.attendance"].with_user(self.rrhh)) as form:
            form.employee_id = self.employee
            form.check_in = utc(0, 8)
            form.check_out = utc(0, 17)
            form.missed_punch = True
        self.assertEqual(day.state, "ok")
        self.assertEqual(self._query(self.rrhh, "2026-11-01", "2026-11-30"), {(self.employee, "missed_punch"): 1})

    def test_cuenta_por_persona_y_periodo(self):
        # Lunes: falta la salida. Martes: llega tarde. Miércoles: dos asistencias sin fichar, es una sola vez.
        self.punch(self.row(100, local(0, 8), 0), self.row(100, local(1, 9), 0), self.row(100, local(1, 17), 1))
        self.env["hr.attendance"].create([
            {"employee_id": self.employee.id, "check_in": utc(2, start), "check_out": utc(2, stop),
             "missed_punch": True} for start, stop in ((8, 12), (13, 17))])
        leave = self._leave(self.night_employee, 3, 8)
        semana = self._query(self.rrhh, "2026-11-02", "2026-11-06")
        self.assertEqual(semana, {
            (self.employee, "missed_punch"): 2, (self.employee, "late"): 1, (self.night_employee, "leave"): 1})
        self.assertEqual(self._query(self.rrhh, "2026-11-04", "2026-11-04"), {(self.employee, "missed_punch"): 1})
        self.assertEqual(self._query(self.rrhh, "2026-11-09", "2026-11-30"), {(self.night_employee, "leave"): 1},
                         "La novedad empezó antes, pero toca el período")
        leave.action_refuse()
        self.assertNotIn((self.night_employee, "leave"), self._query(self.rrhh, "2026-11-01", "2026-11-30"))

    def test_falla_del_reloj_no_se_cuenta(self):
        self.punch(self.row(100, local(0, 17), 1))
        self.day_of(self.employee, 0).attendance_ids.with_user(self.rrhh).missed_punch = False
        self.assertFalse(self._query(self.rrhh, "2026-11-01", "2026-11-30"))

    def test_quien_ve_solo_fichadas_no_ve_novedades(self):
        self._leave(self.employee, 3, 3)
        self.punch(self.row(100, local(0, 17), 1))
        self.assertEqual(
            self._query(self.asistencias, "2026-11-01", "2026-11-30"), {(self.employee, "missed_punch"): 1})

    def test_cada_fila_abre_su_origen(self):
        leave = self._leave(self.employee, 3, 3)
        self.punch(self.row(100, local(0, 17), 1))
        self.env.flush_all()
        rows = self.env["hr.attendance.event.report"].with_user(self.rrhh).search(
            [("employee_id", "=", self.employee.id)])
        self.assertEqual({(a["res_model"], a["res_id"]) for a in (row.action_open_origin() for row in rows)}, {
            ("hr.leave", leave.id), ("hr.attendance", self.day_of(self.employee, 0).attendance_ids.id)})
