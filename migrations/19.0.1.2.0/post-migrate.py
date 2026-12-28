"""@file
Las asistencias a las que hoy les falta una fichada quedan marcadas como «No fichó».

Las que ya se corrigieron no se pueden reconocer: hasta esta versión, cargar la hora borraba la marca.
"""


def migrate(cr, version):
    cr.execute("UPDATE hr_attendance SET missed_punch = TRUE WHERE missing_check_in OR missing_check_out")
