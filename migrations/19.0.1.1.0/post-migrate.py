"""@file
El motivo "Olvido de fichada" pasa a contar como tardanza en las bases ya instaladas (el dato es noupdate).
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE hr_attendance_day_reason SET counts_as_late = TRUE
         WHERE id = (SELECT res_id FROM ir_model_data
                      WHERE module = 'hr_crucianelli_attendance' AND name = 'reason_forgot_punch')
    """)
