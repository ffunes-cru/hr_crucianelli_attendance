"""@file
Tests de la importación del reloj y del armado de asistencias a partir de las fichadas.
"""
from unittest.mock import patch

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import AttendanceControlCase, local, utc


@tagged("post_install", "-at_install")
class TestClockSync(AttendanceControlCase):
    """Fichadas crudas, vinculación por legajo y pares entrada/salida."""

    def _attendances(self, employee):
        return self.env["hr.attendance"].search([("employee_id", "=", employee.id)], order="check_in")

    def test_entrada_y_salida_arman_una_asistencia(self):
        punches = self.punch(self.row(100, local(0, 8), 0), self.row(100, local(0, 17), 1))
        attendance = self._attendances(self.employee)
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_in, utc(0, 8))
        self.assertEqual(attendance.check_out, utc(0, 17))
        self.assertEqual((attendance.in_mode, attendance.out_mode), ("clock", "clock"))
        self.assertEqual(punches.mapped("state"), ["done", "done"])
        self.assertEqual(attendance.punch_in_id | attendance.punch_out_id, punches)

    def test_tipo_como_texto(self):
        """Algunos drivers devuelven `CheckType` como texto."""
        self.punch(self.row(100, local(0, 8), "0"), self.row(100, local(0, 17), "1 "))
        self.assertEqual(self._attendances(self.employee).check_out, utc(0, 17))

    def test_importar_dos_veces_no_duplica(self):
        rows = [self.row(100, local(0, 8), 0), self.row(100, local(0, 17), 1)]
        self.punch(*rows)
        self.assertFalse(self.punch(*rows))
        self.assertEqual(len(self._attendances(self.employee)), 1)

    def test_legajo_desconocido_se_guarda_y_se_vincula_despues(self):
        punches = self.punch(self.row(999, local(0, 8), 0), self.row(999, local(0, 17), 1))
        self.assertEqual(punches.mapped("state"), ["unmatched", "unmatched"])
        self.assertFalse(punches.employee_id)
        new = self.env["hr.employee"].create({
            "name": "Nuevo", "legajo": 999, "resource_calendar_id": self.day_calendar.id})
        punches.action_match_employees()
        self.assertEqual(punches.mapped("state"), ["done", "done"])
        self.assertEqual(self._attendances(new).check_out, utc(0, 17))

    def test_legajo_de_otra_empresa_no_vincula(self):
        other_company = self.env["res.company"].create({"name": "Empresa B"})
        self.env["hr.employee"].create({"name": "De B", "legajo": 555, "company_id": other_company.id})
        punches = self.punch(self.row(555, local(0, 8), 0))
        self.assertEqual(punches.state, "unmatched")

    def test_entrada_duplicada_se_ignora(self):
        punches = self.punch(
            self.row(100, local(0, 8), 0), self.row(100, local(0, 8, 1), 0), self.row(100, local(0, 17), 1),
            self.row(100, local(0, 17, 1), 1))
        self.assertEqual(punches.mapped("state"), ["done", "ignored", "done", "ignored"])
        attendance = self._attendances(self.employee)
        self.assertEqual((attendance.check_in, attendance.check_out), (utc(0, 8), utc(0, 17)))

    def test_tipo_desconocido_se_ignora(self):
        punches = self.punch(self.row(100, local(0, 8), 5))
        self.assertEqual(punches.state, "ignored")
        self.assertFalse(self._attendances(self.employee))

    def test_entrada_sin_salida_se_cierra_tecnicamente(self):
        self.punch(self.row(100, local(0, 8), 0), self.row(100, local(1, 8), 0), self.row(100, local(1, 17), 1))
        first, second = self._attendances(self.employee)
        self.assertTrue(first.missing_check_out)
        self.assertEqual(first.out_mode, "technical")
        self.assertLess(first.worked_hours, 0.01)
        self.assertFalse(second.missing_check_out)
        self.assertEqual(second.check_out, utc(1, 17))

    def test_salida_sin_entrada(self):
        self.punch(self.row(100, local(0, 17), 1))
        attendance = self._attendances(self.employee)
        self.assertTrue(attendance.missing_check_in)
        self.assertEqual(attendance.check_out, utc(0, 17))
        self.assertLess(attendance.worked_hours, 0.01)

    def test_salida_muy_lejos_de_la_entrada_no_es_su_par(self):
        self.punch(self.row(100, local(0, 8), 0), self.row(100, local(1, 17), 1))
        first, second = self._attendances(self.employee)
        self.assertTrue(first.missing_check_out)
        self.assertTrue(second.missing_check_in)

    def test_fichada_fuera_de_orden_queda_a_revisar(self):
        self.punch(self.row(100, local(1, 8), 0), self.row(100, local(1, 17), 1))
        late = self.punch(self.row(100, local(0, 8), 0))
        self.assertEqual(late.state, "review")
        self.assertEqual(len(self._attendances(self.employee)), 1)

    def test_turno_noche_es_una_sola_asistencia(self):
        self.punch(self.row(200, local(0, 21, 55), 0), self.row(200, local(1, 6, 5), 1))
        attendance = self._attendances(self.night_employee)
        self.assertEqual(len(attendance), 1)
        self.assertEqual(attendance.check_out, utc(1, 6, 5))

    def test_sync_por_lotes(self):
        rows = [self.row(100, local(day, hour), kind) for day in range(3) for hour, kind in ((8, 0), (17, 1))]
        self.clock.batch_size = 4

        def fetch(clock, after_id, limit):
            return [row for row in rows if row["Logid"] > after_id][:limit]

        with patch.object(type(self.clock), "_fetch_rows", fetch):
            self.assertEqual(self.clock._sync(), 6)
            self.assertEqual(self.clock._sync(), 0)
        self.assertEqual(self.clock.last_log_id, rows[-1]["Logid"])
        self.assertEqual(len(self._attendances(self.employee)), 3)
        self.assertFalse(self.clock.last_error)

    def test_error_de_conexion_se_muestra(self):
        def fetch(clock, after_id, limit):
            raise ConnectionError("sin red")

        logger = "odoo.addons.hr_crucianelli_attendance.models.hr_attendance_clock"
        with patch.object(type(self.clock), "_fetch_rows", fetch), mute_logger(logger), \
                self.assertRaises(UserError):
            self.clock.action_sync()

    def test_fichada_no_se_edita(self):
        punch = self.punch(self.row(100, local(0, 8), 0))
        with self.assertRaises(UserError):
            punch.sudo().timestamp = utc(0, 9)

    def test_schema_y_tabla_validos(self):
        with self.assertRaises(ValidationError):
            self.clock.table_name = "Checkinout]; DROP TABLE x --"
