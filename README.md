# Control de fichadas (`hr_crucianelli_attendance`)

Trae las fichadas del reloj (ticketera, base MSSQL) a **Asistencias** de Odoo 19 y controla cada día
contra el turno esperado. Reemplaza al prototipo `rrhh_shift`.

Depende de `hr_attendance`, de `hr_crucianelli` (usa su `legajo` y su rol *Responsable de sector*) y de
`hr_crucianelli_holidays` (las ausencias se regularizan con sus tipos de novedad).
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

RR. HH. regulariza cada día irregular como **justificada** o **no justificada**.

### Ausencias: se regularizan con una novedad

Una ausencia de día completo queda respaldada por una novedad (`hr.leave`), para que el ausentismo y la
liquidación la lean de un solo lugar. La **descripción** es obligatoria.

| Caso | Qué pasa |
|---|---|
| La novedad ya estaba aprobada | El día no tiene turno esperado: la ausencia no aparece |
| Se justifica la ausencia | Se elige la **calificación** (el tipo de novedad) y se crea la novedad aprobada |
| Se marca no justificada | Se crea la novedad del tipo marcado como *Falta injustificada* |
| Ya hay una novedad cargada sin aprobar | Se toma esa y se aprueba; no se crea otra |
| La novedad se aprueba después | El día se reevalúa solo y la ausencia se cierra |
| Se rechaza o borra la novedad | El día vuelve a irregular |
| *Deshacer* en el día | Rechaza la novedad y el día vuelve a irregular |

La novedad se crea con permisos del sistema: quien regulariza fichadas no necesita permisos de Ausencias.

### El resto: con un motivo

Llegada tarde, salidas y fichada faltante se justifican con un **motivo** (*Asistencias › Configuración ›
Motivos de justificación*). Un permiso por horas aprobado acorta el turno esperado, así que esa tardanza
no aparece. Cada motivo puede **contar como tardanza** (por ejemplo, el olvido de la tarjeta), y al
justificar RR. HH. marca si ese tiempo **se paga**.

Si después de regularizar alguien corrige una asistencia y las irregularidades cambian, la
regularización se deshace y queda anotado en el historial del día.

## «No fichó» y la consulta por persona

Cuando al reloj le falta una fichada, la asistencia queda marcada **No fichó**, y la marca **sigue** después de cargar
la hora real. RR. HH. la puede poner o sacar a mano en la asistencia:

- La persona vino y no fichó nada (o el reloj todavía no está conectado): cargar la asistencia con sus horas y marcar
  *No fichó*. Si el día figuraba como ausencia, la ausencia se va sola.
- Fue una falla del reloj: desmarcarla, para que no se le cuente.

*Asistencias › Control de fichadas › **Novedades y fichadas*** pide un período (propone el mes en curso) y muestra
**cuántas veces** no fichó, llegó tarde o tuvo una novedad aprobada cada persona. «No fichó» cuenta días: si faltaron
la entrada y la salida del mismo día es una vez. Una novedad entra si toca el período, aunque haya empezado antes. En
la vista de lista, cada fila abre su asistencia o su novedad. Que las repeticiones sean una tardanza o una sanción lo
decide RR. HH.: Odoo solo las cuenta.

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
| Asistencias: Usuario (RR. HH.) | Todos los días de control, regulariza; ve las fichadas crudas y la consulta. Las novedades de la consulta piden además *Ausencias: Encargado* (gestionar todas las solicitudes) |
| Asistencias: Responsable | Días de control de su equipo, sólo lectura |
| Gestión de Personas: Responsable de sector | Días de control de sus sectores autorizados, sólo lectura |
| Administrador del sistema | Crea y edita relojes y su contraseña |

## Límites conocidos

- Una fichada que llega **fuera de orden** (anterior a asistencias ya armadas del empleado) queda *a
  revisar* y no se aplica sola.
- La fecha de ingreso no se mira: con el control de ausencias activo, cargarle el legajo a alguien
  antes de que empiece a trabajar le genera ausencias.
- Los horarios flexibles no se controlan.
- La novedad que se crea al regularizar cubre la fecha del día de control. En un **turno noche** no cubre
  el tramo de la madrugada siguiente.
- Las ausencias sólo se generan mirando 3 días hacia atrás: si se rechaza una novedad más vieja que eso y el
  día no existía, la ausencia no se vuelve a crear sola.
- La tolerancia de entrada y de salida es de cada horario y por defecto es 0.

## Tests

```sh
.venv/bin/python odoo-bin -d <base_de_prueba> --addons-path=addons,odoo/addons \
    -i hr_crucianelli_attendance --test-tags=/hr_crucianelli_attendance --stop-after-init
```

## Licencia

AGPL-3.0. Ver `LICENSE`.
