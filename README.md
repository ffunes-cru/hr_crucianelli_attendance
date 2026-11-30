# Control de fichadas (`hr_crucianelli_attendance`)

Trae las fichadas del reloj (ticketera, base MSSQL) a **Asistencias** de Odoo 19 y controla cada día
contra el turno esperado. Reemplaza al prototipo `rrhh_shift`.

Depende de `hr_attendance` y de `hr_crucianelli` (usa su `legajo` y su rol *Responsable de sector*).
Como las fichadas terminan en `hr.attendance`, la liquidación (`payroll_arg_attendance`) las lee sin
ningún puente.

## Cómo funciona

1. **Reloj** (`hr.attendance.clock`, *Asistencias > Configuración > Relojes de fichadas*). Un reloj es
   una tabla `Checkinout` (`Logid`, `Userid`, `CheckTime`, `CheckType`) de un servidor MSSQL y pertenece
   a una empresa. Un cron cada 30 minutos trae las filas nuevas por `Logid`, en lotes.
2. **Fichada cruda** (`hr.attendance.punch`). Se guardan todas las filas, tal como vinieron, y no se
   editan. El empleado se busca por legajo dentro de la empresa del reloj. Si no hay empleado con ese
   legajo, la fichada queda *sin vincular* y se procesa sola cuando RR. HH. carga el legajo.
3. **Asistencia** (`hr.attendance`). Una entrada abre una asistencia y la salida siguiente la cierra,
   así el turno noche es una sola asistencia. Dos fichadas iguales seguidas (dentro de la ventana de
   duplicados) cuentan como una. Si falta la entrada o la salida, la asistencia queda de un segundo y
   marcada (*Falta la entrada* / *Falta la salida*): no se inventan horas. RR. HH. carga la hora real en
   la asistencia y la marca se quita sola.
4. **Día de control** (`hr.attendance.day`, *Asistencias > Control de fichadas*). Uno por empleado y
   fecha, la del **inicio del turno**. Compara las asistencias con el turno esperado: el horario vigente
   en esa fecha, sin feriados ni licencias aprobadas.

## Irregularidades

| Irregularidad | Cuándo |
|---|---|
| Ausencia | Día laborable terminado sin ninguna fichada |
| Llegada tarde | Entró después del inicio del turno más la tolerancia de entrada |
| Salida anticipada | Salió antes del fin del turno menos la tolerancia de salida |
| Salida intermedia | Tiempo afuera entre dos asistencias, dentro del horario (el almuerzo no cuenta) |
| Falta la entrada / la salida | El reloj registró una sola de las dos |
| Fichada en día no laborable | Fichó un día sin turno (franco, feriado o licencia) |

Las horas extra no son una irregularidad: las calcula el motor de horas extras de Asistencias.

RR. HH. regulariza cada día irregular como **justificada** (con un motivo) o **no justificada**. Los
motivos son para lo que no es licencia (olvido de fichada, falla del reloj, permiso del responsable):
una ausencia por enfermedad, vacaciones o estudio se carga como licencia, y entonces el día deja de
tener turno esperado y la ausencia desaparece. Así el control de fichadas no guarda datos de salud.

Si después de regularizar alguien corrige una asistencia y las irregularidades cambian, la
regularización se deshace y queda anotado en el historial del día.

## Puesta en marcha

1. Instalar `pymssql` en el servidor de Odoo (`pip install pymssql`).
2. Cargar el legajo de los empleados y su horario de trabajo (con zona horaria). En cada horario,
   las tolerancias de entrada y de salida (5 minutos por defecto).
3. Marcar *No controlar fichadas* (ficha del empleado, pestaña Ajustes) a quien no ficha.
4. Crear el reloj como administrador del sistema (sólo ese rol ve y carga la contraseña). *Importar
   desde* evita traer la historia vieja. *Probar conexión* y *Sincronizar ahora*.
5. Revisar *Fichadas por resolver*: las *sin vincular* son legajos que faltan cargar.
6. En *Asistencias > Configuración > Ajustes*, cargar **Control de ausencias desde**. Sin esa fecha no
   se generan ausencias; sólo se controlan los días con fichadas.

## Quién ve qué

| Rol | Acceso |
|---|---|
| Asistencias: Administrador | Todo; configura motivos; ve los relojes |
| Asistencias: Usuario (RR. HH.) | Todos los días de control, regulariza; ve las fichadas crudas |
| Asistencias: Responsable | Días de control de su equipo, sólo lectura |
| Gestión de Personas: Responsable de sector | Días de control de sus sectores autorizados, sólo lectura |
| Administrador del sistema | Crea y edita relojes y su contraseña |

## Límites conocidos

- Una fichada que llega **fuera de orden** (anterior a asistencias ya armadas del empleado) queda *a
  revisar* y no se aplica sola.
- La fecha de ingreso no se mira: con el control de ausencias activo, cargarle el legajo a alguien
  antes de que empiece a trabajar le genera ausencias.
- Los horarios flexibles no se controlan.

## Tests

```sh
.venv/bin/python odoo-bin -d <base_de_prueba> --addons-path=addons,odoo/addons \
    -i hr_crucianelli_attendance --test-tags=/hr_crucianelli_attendance --stop-after-init
```

## Licencia

AGPL-3.0. Ver `LICENSE`.
