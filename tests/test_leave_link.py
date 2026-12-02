"""@file
Tests de la unión entre el control de fichadas y las novedades: la ausencia se regulariza con una
novedad, y una novedad que cambia de estado reevalúa sus días.
"""
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from .common import AttendanceControlCase, local


@tagged("post_install", "-at_install")
class TestLeaveLink(AttendanceControlCase):
    """Regularización de ausencias con novedades."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.attendance_control_start = local(0, 0).date()
        cls.sick = cls.env.ref("hr_crucianelli_holidays.leave_type_enfermedad")
        cls.special = cls.env.ref("hr_crucianelli_holidays.leave_type_licencia_especial")
        # Con aprobación, para probar también el camino de la novedad pendiente; `sick` queda sin validación.
        cls.special.leave_validation_type = "hr"
        cls.sick.leave_validation_type = "no_validation"
        cls.unjustified = cls.env.ref("hr_crucianelli_holidays.leave_type_falta_injustificada")
        cls.Leave = cls.env["hr.leave"].with_context(leave_skip_date_check=True)

    def _absence(self, day=0):
        """@return El día de control de la ausencia del empleado de día en el día `day`."""
        self.Day._create_absences(today=local(day, 0).date())
        absence = self.day_of(self.employee, day)
        self.assertEqual(self.codes(absence), {"absence": 480})
        return absence

    def _leave(self, leave_type, day=0, **vals):
        return self.Leave.create({
            "name": "Novedad de prueba", "employee_id": self.employee.id, "holiday_status_id": leave_type.id,
            "request_date_from": local(day, 0).date(), "request_date_to": local(day, 0).date(), **vals})

    def test_justificar_pide_calificacion_y_descripcion(self):
        day = self._absence()
        with self.assertRaises(UserError):
            day.action_justify()
        day.leave_type_id = self.special
        with self.assertRaises(UserError):
            day.action_justify()
        with self.assertRaises(UserError):
            day.action_unjustify()
        self.assertEqual(day.state, "irregular")

    def test_justificar_crea_la_novedad(self):
        day = self._absence()
        day.write({"leave_type_id": self.special.id, "note": "Mudanza"})
        day.action_justify()
        leave = day.leave_id
        self.assertEqual((day.state, day.justification), ("regularized", "justified"))
        self.assertEqual((leave.state, leave.holiday_status_id, leave.name), ("validate", self.special, "Mudanza"))
        self.assertEqual(leave.request_date_from, day.date)
        # La novedad saca el día del turno esperado, pero el día regularizado no se pierde.
        day._evaluate()
        self.assertTrue(day.exists())
        self.assertEqual(day.state, "regularized")

    def test_no_justificada_crea_la_falta(self):
        day = self._absence()
        day.note = "No avisó"
        day.action_unjustify()
        self.assertEqual(day.justification, "unjustified")
        self.assertEqual(day.leave_id.holiday_status_id, self.unjustified)
        self.assertEqual(day.leave_id.state, "validate")

    def test_deshacer_rechaza_la_novedad(self):
        day = self._absence()
        day.note = "No avisó"
        day.action_unjustify()
        leave = day.leave_id
        day.action_reset()
        self.assertEqual(leave.state, "refuse")
        self.assertEqual((day.state, day.justification, day.leave_id), ("irregular", False, self.Leave))
        # Llegó el certificado: ahora se justifica con otra novedad.
        day.leave_type_id = self.special
        day.action_justify()
        self.assertEqual(day.leave_id.holiday_status_id, self.special)

    def test_toma_la_novedad_pendiente(self):
        day = self._absence()
        pending = self._leave(self.special)
        self.assertEqual(pending.state, "confirm")
        day.write({"leave_type_id": self.sick.id, "note": "Ya estaba cargada"})
        day.action_justify()
        self.assertEqual(day.leave_id, pending)
        self.assertEqual(pending.state, "validate")
        self.assertEqual(self.Leave.search_count([("employee_id", "=", self.employee.id)]), 1)

    def test_novedad_pendiente_no_coincide_con_la_regularizacion(self):
        day = self._absence()
        self._leave(self.special)
        day.note = "No avisó"
        with self.assertRaises(UserError):
            day.action_unjustify()

    def test_novedad_aprobada_despues_cierra_la_ausencia(self):
        day = self._absence()
        leave = self._leave(self.special)
        self.assertTrue(day.exists())
        leave.action_approve()
        self.assertFalse(day.exists())

    def test_novedad_sin_validacion_cierra_la_ausencia_al_cargarla(self):
        day = self._absence()
        leave = self._leave(self.sick)
        self.assertEqual(leave.state, "validate")
        self.assertFalse(day.exists())

    def test_rechazar_la_novedad_devuelve_el_dia(self):
        day = self._absence()
        day.write({"leave_type_id": self.special.id, "note": "Mudanza"})
        day.action_justify()
        day.leave_id.action_refuse()
        self.assertEqual((day.state, day.justification, day.leave_id), ("irregular", False, self.Leave))
        self.assertEqual(self.codes(day), {"absence": 480})

    def test_tardanza_sigue_con_motivo(self):
        self.punch(self.row(100, local(0, 8, 20), 0), self.row(100, local(0, 17), 1))
        day = self.day_of(self.employee, 0)
        self.assertFalse(day.has_absence)
        self.assertTrue(day.counts_as_late)
        day.write({"reason_id": self.env.ref("hr_crucianelli_attendance.reason_authorized").id, "is_paid": True})
        day.action_justify()
        self.assertFalse(day.leave_id)
        self.assertTrue(day.is_paid)

    def test_motivo_que_cuenta_como_tardanza(self):
        self.punch(self.row(100, local(0, 17), 1))
        day = self.day_of(self.employee, 0)
        self.assertEqual(self.codes(day), {"missing_in": 0})
        self.assertFalse(day.counts_as_late)
        day.reason_id = self.env.ref("hr_crucianelli_attendance.reason_forgot_punch")
        day.action_justify()
        self.assertTrue(day.counts_as_late)

    def test_quien_regulariza_no_necesita_permisos_de_novedades(self):
        day = self._absence()
        rrhh = new_test_user(self.env, login="regulariza", groups="hr_attendance.group_hr_attendance_user")
        day = day.with_user(rrhh)
        day.write({"leave_type_id": self.special.id, "note": "Mudanza"})
        day.action_justify()
        self.assertEqual(day.sudo().leave_id.state, "validate")
