"""@file
Día de control de fichadas: compara lo fichado con el turno esperado y guarda las irregularidades.

Hay un día por empleado y fecha. La fecha es la del **inicio del turno**: un turno noche que entra el
lunes a las 22 y sale el martes a las 6 es el día lunes, y también lo son las asistencias de esa
madrugada. El turno esperado sale del horario vigente en esa fecha (versión del empleado), sin los
feriados ni las licencias aprobadas, así que un cambio de horario no reescribe los días anteriores y
un día de licencia no figura como ausencia.

Una ausencia de día completo se regulariza con una novedad (`hr.leave`): al justificarla se elige el
tipo y se crea la novedad, o se toma la que ya esté cargada; al marcarla no justificada se crea la
falta injustificada. Así el ausentismo y la liquidación leen cada ausencia de un solo lugar. Las demás
irregularidades se regularizan con un motivo propio.

El día se evalúa (`_evaluate`) cuando cambia una asistencia suya y desde el cron, que además crea los
días de ausencia: un día laborable terminado sin ninguna fichada.
"""
from collections import defaultdict
from datetime import datetime, time, timedelta
from itertools import pairwise

import pytz

from odoo import api, fields, models
from odoo.exceptions import UserError

## Dos tramos de trabajo separados por menos de esto son el mismo turno (el descanso entre jornadas
## es de 12 horas, Art. 197 LCT; un turno cortado no llega a 8 horas de corte).
SHIFT_GAP = timedelta(hours=8)
## Una entrada hasta este tiempo antes del inicio de un turno pertenece a ese turno.
EARLY_MARGIN = timedelta(hours=3)
## Una asistencia abierta más que esto ya no espera su salida.
MAX_OPEN = timedelta(hours=16)
## Días hacia atrás que revisa el cron para crear ausencias.
ABSENCE_LOOKBACK = 3

IRREGULARITY_TYPES = [
    ("absence", "Ausencia"),
    ("late_in", "Llegada tarde"),
    ("early_out", "Salida anticipada"),
    ("mid_exit", "Salida intermedia"),
    ("missing_in", "Falta la entrada"),
    ("missing_out", "Falta la salida"),
    ("rest_day_work", "Fichada en día no laborable"),
]


def _minutes(delta):
    """@return Minutos enteros de un `timedelta` (los segundos sueltos no cuentan)."""
    return int(delta.total_seconds() // 60)


class HrAttendanceDay(models.Model):
    """Un día de un empleado en el control de fichadas."""

    _name = "hr.attendance.day"
    _description = "Día de control de fichadas"
    _inherit = ["mail.thread"]
    _order = "date desc, employee_id"

    employee_id = fields.Many2one("hr.employee", string="Empleado", required=True, index=True, ondelete="cascade")
    date = fields.Date(string="Fecha", required=True, index=True)
    company_id = fields.Many2one(related="employee_id.company_id", store=True)
    department_id = fields.Many2one(related="employee_id.department_id", store=True, string="Sector")
    legajo = fields.Integer(related="employee_id.legajo")
    attendance_ids = fields.One2many("hr.attendance", "control_day_id", string="Asistencias")

    expected_start = fields.Datetime(string="Entrada esperada", readonly=True)
    expected_end = fields.Datetime(string="Salida esperada", readonly=True)
    expected_hours = fields.Float(string="Horas esperadas", readonly=True)
    first_check_in = fields.Datetime(string="Entrada", readonly=True)
    last_check_out = fields.Datetime(string="Salida", readonly=True)
    worked_hours = fields.Float(string="Horas trabajadas", readonly=True)

    state = fields.Selection(
        [
            ("pending", "En curso"),
            ("ok", "Sin irregularidades"),
            ("irregular", "Irregular"),
            ("regularized", "Regularizado"),
        ],
        string="Estado", required=True, default="pending", index=True, tracking=True,
    )
    line_ids = fields.One2many("hr.attendance.day.line", "day_id", string="Irregularidades", readonly=True)
    irregularity_summary = fields.Char(string="Irregularidades (resumen)", readonly=True)

    justification = fields.Selection(
        [("justified", "Justificada"), ("unjustified", "No justificada")],
        string="Justificación", readonly=True, tracking=True,
    )
    reason_id = fields.Many2one("hr.attendance.day.reason", string="Motivo", tracking=True)
    note = fields.Text(string="Descripción")
    has_absence = fields.Boolean(string="Es una ausencia", compute="_compute_has_absence", store=True)
    leave_type_id = fields.Many2one(
        "hr.leave.type", string="Calificación", tracking=True,
        domain="[('is_unjustified', '=', False), ('company_id', 'in', [company_id, False])]",
        help="Tipo de novedad con el que se justifica la ausencia. Al justificar se crea la novedad de ese tipo.",
    )
    leave_id = fields.Many2one(
        "hr.leave", string="Novedad", readonly=True, copy=False, ondelete="set null",
        help="Novedad que respalda la regularización de la ausencia.",
    )
    is_paid = fields.Boolean(
        string="Se paga", tracking=True,
        help="RR. HH. lo marca al justificar una llegada tarde o una salida, cuando ese tiempo se paga igual.",
    )
    counts_as_late = fields.Boolean(
        string="Cuenta como tardanza", compute="_compute_counts_as_late", store=True,
        help="El día tiene una llegada tarde, o se regularizó con un motivo que cuenta como tardanza.",
    )
    regularized_by = fields.Many2one("res.users", string="Regularizó", readonly=True)
    regularized_date = fields.Datetime(string="Fecha de regularización", readonly=True)

    _employee_date_uniq = models.Constraint(
        "UNIQUE(employee_id, date)", "Ya existe el día de control de ese empleado en esa fecha.")

    @api.depends("employee_id", "date")
    def _compute_display_name(self):
        for day in self:
            date = day.date.strftime("%d/%m/%Y") if day.date else ""
            day.display_name = f"{day.employee_id.name or ''} — {date}"

    @api.depends("line_ids.type")
    def _compute_has_absence(self):
        for day in self:
            day.has_absence = "absence" in day.line_ids.mapped("type")

    @api.depends("line_ids.type", "reason_id.counts_as_late", "state")
    def _compute_counts_as_late(self):
        for day in self:
            day.counts_as_late = "late_in" in day.line_ids.mapped("type") or (
                day.state == "regularized" and day.reason_id.counts_as_late)

    # ------------------------------------------------------------------
    # Turno esperado
    # ------------------------------------------------------------------
    @api.model
    def _expected_shifts(self, employee, date_from, date_to):
        """Turnos esperados de un empleado, por fecha de inicio.

        Pide los tramos de trabajo (horario vigente menos feriados y licencias) con un día de margen
        a cada lado y junta en un turno los tramos separados por menos de `SHIFT_GAP`: así el
        almuerzo no parte el turno y el turno noche (22 a 24 + 0 a 6) queda entero en el día en que
        empieza.

        @param employee hr.employee (con sudo).
        @param date_from Primera fecha.
        @param date_to Última fecha.
        @return dict {fecha: [(inicio, fin), ...]} con los tramos del turno en UTC sin zona. Las
                fechas sin turno no están.
        """
        tz = pytz.timezone(employee._get_tz())
        start = tz.localize(datetime.combine(date_from - timedelta(days=1), time.min))
        stop = tz.localize(datetime.combine(date_to + timedelta(days=2), time.min))
        intervals = sorted(
            (interval[0].astimezone(tz), interval[1].astimezone(tz))
            for interval in employee._get_expected_attendances(start, stop)
        )
        shifts = []
        for segment in intervals:
            if shifts and segment[0] - shifts[-1][-1][1] < SHIFT_GAP:
                shifts[-1].append(segment)
            else:
                shifts.append([segment])
        result = {}
        for shift in shifts:
            shift_date = shift[0][0].date()
            if date_from <= shift_date <= date_to:
                result[shift_date] = [
                    (seg_start.astimezone(pytz.utc).replace(tzinfo=None),
                     seg_stop.astimezone(pytz.utc).replace(tzinfo=None))
                    for seg_start, seg_stop in shift
                ]
        return result

    @api.model
    def _is_flexible(self, employee, date):
        """@return True si en esa fecha el empleado tiene horario flexible (no se le controla el turno)."""
        version = employee._get_version(date)
        return bool(version.is_flexible) if version else not employee.resource_calendar_id

    @api.model
    def _date_for_attendance(self, attendance):
        """Fecha del día de control de una asistencia.

        Es la del turno en curso o por empezar cuando entró (de ayer, de hoy o de mañana); si no
        entró cerca de ningún turno, la fecha local de la entrada.

        @param attendance hr.attendance (con sudo).
        @return Fecha.
        """
        employee = attendance.employee_id
        tz = pytz.timezone(employee._get_tz())
        local_date = pytz.utc.localize(attendance.check_in).astimezone(tz).date()
        shifts = self._expected_shifts(
            employee, local_date - timedelta(days=1), local_date + timedelta(days=1))
        for shift_date in sorted(shifts):
            segments = shifts[shift_date]
            if segments[0][0] - EARLY_MARGIN <= attendance.check_in < segments[-1][1]:
                return shift_date
        return local_date

    @api.model
    def _get_or_create(self, employee, date):
        """@return El día de control del empleado en esa fecha; lo crea si no existe."""
        day = self.search([("employee_id", "=", employee.id), ("date", "=", date)], limit=1)
        return day or self.create({"employee_id": employee.id, "date": date})

    # ------------------------------------------------------------------
    # Evaluación
    # ------------------------------------------------------------------
    def _detect(self, segments, flexible, now):
        """Irregularidades del día según sus asistencias y su turno.

        @param segments Tramos del turno esperado, o lista vacía si no es laborable.
        @param flexible True si el horario es flexible.
        @param now Momento de la evaluación (UTC sin zona).
        @return (irregularidades {tipo: minutos}, en_curso).
        """
        self.ensure_one()
        attendances = self.attendance_ids.sorted("check_in")
        found = {}
        pending = False
        if any(attendances.mapped("missing_check_in")):
            found["missing_in"] = 0
        open_attendances = attendances.filtered(lambda a: not a.check_out)
        stale = open_attendances.filtered(lambda a: now - a.check_in > MAX_OPEN)
        if stale or any(attendances.mapped("missing_check_out")):
            found["missing_out"] = 0
        if open_attendances - stale:
            pending = True

        if not segments:
            if attendances and not flexible:
                found["rest_day_work"] = _minutes(timedelta(hours=sum(attendances.mapped("worked_hours"))))
            return found, pending

        calendar = self.employee_id._get_version(self.date).resource_calendar_id \
            or self.employee_id.resource_calendar_id
        tolerance_in = calendar.attendance_tolerance_in if calendar else 0
        tolerance_out = calendar.attendance_tolerance_out if calendar else 0
        start, end = segments[0][0], segments[-1][1]
        if not attendances:
            if now >= end:
                found["absence"] = _minutes(sum((seg[1] - seg[0] for seg in segments), timedelta()))
            else:
                pending = True
            return found, pending

        real_ins = attendances.filtered(lambda a: not a.missing_check_in)
        if real_ins:
            late = _minutes(real_ins[0].check_in - start)
            if late > tolerance_in:
                found["late_in"] = late
        real_outs = attendances.filtered(lambda a: a.check_out and not a.missing_check_out)
        if real_outs and not open_attendances:
            early = _minutes(end - max(real_outs.mapped("check_out")))
            if early > tolerance_out:
                found["early_out"] = early

        # Salidas intermedias: tiempo entre dos asistencias que cae dentro de un tramo del turno.
        away = timedelta()
        for previous, following in pairwise(attendances):
            if previous.missing_check_out or following.missing_check_in or not previous.check_out:
                continue
            for seg_start, seg_stop in segments:
                overlap = min(following.check_in, seg_stop) - max(previous.check_out, seg_start)
                if overlap > timedelta():
                    away += overlap
        if _minutes(away) > tolerance_out:
            found["mid_exit"] = _minutes(away)
        return found, pending

    def _evaluate(self):
        """Recalcula el turno esperado, los horarios reales, las irregularidades y el estado.

        Un día regularizado sigue regularizado mientras tenga las mismas irregularidades; si
        cambian (alguien corrigió una asistencia), vuelve a irregular o pasa a sin irregularidades.
        Un día sin asistencias que no es una ausencia (no es laborable, o la empresa no controla
        ausencias en esa fecha) no tiene nada que controlar y se borra, salvo que esté regularizado.
        """
        now = fields.Datetime.now()
        labels = dict(IRREGULARITY_TYPES)
        to_unlink = self.browse()
        for day in self.sudo().exists():
            if day.state == "regularized" and day.leave_id.state == "validate":
                # La novedad que la respalda sacó el día del turno esperado: no hay nada que reevaluar.
                continue
            employee = day.employee_id
            segments = self._expected_shifts(employee, day.date, day.date).get(day.date, [])
            flexible = self._is_flexible(employee, day.date)
            if flexible:
                segments = []
            attendances = day.attendance_ids
            control_start = employee.company_id.attendance_control_start
            absence_controlled = bool(segments) and control_start and day.date >= control_start
            if not attendances and not absence_controlled and day.state != "regularized":
                to_unlink |= day
                continue
            found, pending = day._detect(segments, flexible, now)

            real_ins = attendances.filtered(lambda a: not a.missing_check_in)
            real_outs = attendances.filtered(lambda a: a.check_out and not a.missing_check_out)
            vals = {
                "expected_start": segments[0][0] if segments else False,
                "expected_end": segments[-1][1] if segments else False,
                "expected_hours": sum((seg[1] - seg[0]).total_seconds() for seg in segments) / 3600.0,
                "first_check_in": min(real_ins.mapped("check_in")) if real_ins else False,
                "last_check_out": max(real_outs.mapped("check_out")) if real_outs else False,
                "worked_hours": sum(attendances.mapped("worked_hours")),
                "irregularity_summary": ", ".join(
                    f"{labels[code]} ({minutes} min)" if minutes else labels[code]
                    for code, minutes in found.items()),
            }
            previous = {line.type: line.minutes for line in day.line_ids}
            if previous != found:
                vals["line_ids"] = [fields.Command.clear()] + [
                    fields.Command.create({"type": code, "minutes": minutes}) for code, minutes in found.items()]

            if found:
                if day.state != "regularized" or set(previous) != set(found):
                    vals["state"] = "irregular"
            else:
                vals["state"] = "pending" if pending else "ok"
            if day.state == "regularized" and vals.get("state", "regularized") != "regularized":
                vals.update(justification=False, regularized_by=False, regularized_date=False)
                day.message_post(body="Cambiaron las fichadas del día: se deshizo la regularización.")
            day.write({key: value for key, value in vals.items() if key == "line_ids" or day[key] != value})
        to_unlink.unlink()

    # ------------------------------------------------------------------
    # Cron
    # ------------------------------------------------------------------
    @api.model
    def _cron_control(self):
        """Reevalúa los días en curso y crea los días de ausencia."""
        self.search([
            "|", ("state", "=", "pending"), ("attendance_ids.check_out", "=", False),
            ("state", "!=", "regularized"),
        ])._evaluate()
        self._create_absences()

    @api.model
    def _create_absences(self, today=None):
        """Crea el día de control de quien no fichó en un día laborable ya terminado.

        Sólo en las empresas con fecha de inicio del control, para los empleados controlados, y
        mirando `ABSENCE_LOOKBACK` días hacia atrás.

        @param today Fecha de corte (por defecto, hoy).
        @return hr.attendance.day creados.
        """
        today = today or fields.Date.context_today(self)
        now = fields.Datetime.now()
        date_from = today - timedelta(days=ABSENCE_LOOKBACK)
        created = self.browse()
        companies = self.env["res.company"].sudo().search([("attendance_control_start", "!=", False)])
        Employee = self.env["hr.employee"].sudo()
        for company in companies:
            first = max(date_from, company.attendance_control_start)
            if first > today:
                continue
            employees = Employee.search(Employee._attendance_control_domain() + [("company_id", "=", company.id)])
            existing = defaultdict(set)
            for day in self.sudo().search([
                ("employee_id", "in", employees.ids), ("date", ">=", first), ("date", "<=", today),
            ]):
                existing[day.employee_id.id].add(day.date)
            for employee in employees:
                shifts = self._expected_shifts(employee, first, today)
                for shift_date, segments in shifts.items():
                    if shift_date in existing[employee.id] or segments[-1][1] > now:
                        continue
                    if self._is_flexible(employee, shift_date):
                        continue
                    created |= self.sudo().create({"employee_id": employee.id, "date": shift_date})
        created._evaluate()
        return created

    # ------------------------------------------------------------------
    # Regularización
    # ------------------------------------------------------------------
    def _regularize(self, justification):
        """Cierra los días irregulares con una justificación.

        Una ausencia se cierra con su novedad (`_regularize_absence`); el resto, sólo con el estado.

        @param justification "justified" o "unjustified".
        @throws UserError El día no está irregular, o a una ausencia le falta la descripción.
        """
        for day in self:
            if day.state != "irregular":
                raise UserError(f"'{day.display_name}' no está irregular.")
            if day.has_absence and not (day.note or "").strip():
                raise UserError(f"Cargá la descripción de la ausencia de '{day.display_name}'.")
        for day in self.filtered("has_absence"):
            day.leave_id = day._regularize_absence(justification)
        self.write({
            "state": "regularized",
            "justification": justification,
            "regularized_by": self.env.uid,
            "regularized_date": fields.Datetime.now(),
        })

    def _regularize_absence(self, justification):
        """Deja la ausencia respaldada por una novedad aprobada.

        Si el empleado ya tiene una novedad cargada que cubre el día (pendiente o aprobada) se toma
        esa; si no, se crea una del tipo elegido, o la falta injustificada. Corre con sudo: quien
        regulariza fichadas no tiene por qué tener permisos sobre las novedades.

        @param justification "justified" o "unjustified".
        @return hr.leave aprobada.
        """
        self.ensure_one()
        Leave = self.env["hr.leave"].sudo().with_context(attendance_day_regularizing=True)
        leave = Leave.search([
            ("employee_id", "=", self.employee_id.id),
            ("state", "in", ("confirm", "validate1", "validate")),
            ("request_date_from", "<=", self.date),
            ("request_date_to", ">=", self.date),
        ], limit=1)
        if leave:
            if leave.holiday_status_id.is_unjustified != (justification == "unjustified"):
                raise UserError(
                    f"'{self.display_name}' ya tiene cargada la novedad «{leave.display_name}». Regularizá el día "
                    "de acuerdo con esa novedad, o rechazala antes.")
        else:
            if justification == "unjustified":
                leave_type = Leave._unjustified_type(self.company_id)
            else:
                leave_type = self.leave_type_id
            leave = Leave.with_context(leave_skip_date_check=True, leave_fast_create=True).create({
                "name": self.note,
                "employee_id": self.employee_id.id,
                "holiday_status_id": leave_type.id,
                "request_date_from": self.date,
                "request_date_to": self.date,
            })
            leave.message_post(body=f"Creada al regularizar la ausencia del {self.date.strftime('%d/%m/%Y')} "
                                    "en el control de fichadas.")
        while leave.state != "validate":
            leave.action_approve()
        return leave

    def action_justify(self):
        """Regulariza como justificada.

        Una ausencia pide la calificación (el tipo de novedad) y la descripción; el resto, el motivo.

        @throws UserError Falta la calificación o el motivo.
        """
        for day in self:
            if day.has_absence and not day.leave_type_id:
                raise UserError(f"Elegí la calificación de la ausencia de '{day.display_name}' antes de justificar.")
            if not day.has_absence and not day.reason_id:
                raise UserError(f"Elegí el motivo de '{day.display_name}' antes de justificar.")
        self._regularize("justified")

    def action_unjustify(self):
        """Regulariza como no justificada. Una ausencia queda como falta injustificada."""
        self._regularize("unjustified")

    def action_reset(self):
        """Deshace la regularización y vuelve a evaluar el día.

        Si la regularización creó o tomó una novedad, la rechaza: la ausencia vuelve a estar sin respaldo.
        """
        days = self.filtered(lambda d: d.state == "regularized")
        leaves = days.sudo().leave_id.filtered(lambda leave: leave.state in ("confirm", "validate1", "validate"))
        if leaves:
            leaves.with_context(attendance_day_regularizing=True).action_refuse()
        days._clear_regularization()
        self._evaluate()

    def _clear_regularization(self):
        """Vuelve los días a irregular, sin justificación ni novedad."""
        self.write({
            "state": "irregular",
            "justification": False,
            "leave_id": False,
            "is_paid": False,
            "regularized_by": False,
            "regularized_date": False,
        })

    @api.model
    def _refresh_for_leaves(self, leaves):
        """Reevalúa los días que tocan unas novedades que cambiaron de estado.

        Una novedad aprobada después de que apareció la ausencia la cierra sola; una novedad que deja
        de estar aprobada devuelve al control los días que respaldaba.

        @param leaves hr.leave que se crearon, aprobaron, rechazaron o cancelaron.
        """
        leaves = leaves.sudo().filtered(lambda leave: leave.employee_id and leave.date_from and leave.date_to)
        if not leaves:
            return
        days = self.sudo().browse()
        for leave in leaves:
            days |= self.sudo().search([
                ("employee_id", "=", leave.employee_id.id),
                ("date", ">=", leave.date_from.date() - timedelta(days=1)),
                ("date", "<=", leave.date_to.date() + timedelta(days=1)),
            ])
        orphans = days.filtered(lambda d: d.state == "regularized" and d.leave_id and d.leave_id.state != "validate")
        orphans._clear_regularization()
        days._evaluate()

    def action_reevaluate(self):
        """Vuelve a evaluar el día (por ejemplo, después de cargar una licencia)."""
        self._evaluate()


class HrAttendanceDayLine(models.Model):
    """Una irregularidad de un día, con sus minutos."""

    _name = "hr.attendance.day.line"
    _description = "Irregularidad de fichada"
    _order = "date desc, id"

    day_id = fields.Many2one("hr.attendance.day", string="Día", required=True, index=True, ondelete="cascade")
    type = fields.Selection(IRREGULARITY_TYPES, string="Irregularidad", required=True, index=True)
    minutes = fields.Integer(string="Minutos")
    employee_id = fields.Many2one(related="day_id.employee_id", store=True)
    department_id = fields.Many2one(related="day_id.department_id", store=True, string="Sector")
    company_id = fields.Many2one(related="day_id.company_id", store=True)
    date = fields.Date(related="day_id.date", store=True)
    day_state = fields.Selection(related="day_id.state", store=True, string="Estado del día")
    justification = fields.Selection(related="day_id.justification", store=True)

    @api.depends("type", "minutes")
    def _compute_display_name(self):
        labels = dict(IRREGULARITY_TYPES)
        for line in self:
            label = labels.get(line.type, "")
            line.display_name = f"{label} ({line.minutes} min)" if line.minutes else label


class HrAttendanceDayReason(models.Model):
    """Motivo con el que RR. HH. justifica una irregularidad.

    No reemplaza a las novedades: una ausencia de día completo se regulariza con su tipo de novedad.
    Estos motivos son para lo demás (llegada tarde, salidas, fichada faltante).
    """

    _name = "hr.attendance.day.reason"
    _description = "Motivo de justificación de fichadas"
    _order = "sequence, name"

    name = fields.Char(string="Motivo", required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    counts_as_late = fields.Boolean(
        string="Cuenta como tardanza",
        help="Un día regularizado con este motivo se cuenta como una llegada tarde (por ejemplo, el olvido de "
        "la tarjeta).",
    )

    _name_uniq = models.Constraint("UNIQUE(name)", "Ya existe ese motivo.")
