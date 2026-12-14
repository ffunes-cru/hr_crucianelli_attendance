# Cómo contribuir a `hr_crucianelli_attendance`

Guía para quien proponga cambios, una persona o una IA. Leela entera antes de armar un pull request (PR).

Este repo es parte del reemplazo de la app de Gestión de Personas por Odoo 19 Community, y corresponde a la fase 2 (control de fichadas).
Trae las fichadas del reloj a Asistencias y el control diario de irregularidades. El detalle está en el [README](README.md).

## Fases del proyecto

La app se reemplaza por partes. Cada fase se diseña cuando le toca, después de que RR. HH. da por buena la
anterior con datos reales.

| Fase | Qué trae | Estado |
|---|---|---|
| 1. Base y padrón | Legajo, CUIL, sectores, puestos, roles | Hecha, en prueba |
| 2. Novedades y vacaciones | Novedades, vacaciones LCT, control de fichadas | Hecha, en prueba |
| 3. Egresos e indicadores | Bajas, rotación, ausentismo | Hecha, en prueba |
| 4. Capacitaciones | Cursos, programa F09-20, eficacia | Paso 1 de 9 hecho; pausada |
| 5. Desarrollo y polivalencia | Perfiles de puesto, evaluaciones, matriz F09-07 | Sin empezar |
| 6. Organigramas y cierre | Organigramas con versiones, la app queda de respaldo | Sin empezar |

La nómina va aparte, en los repos `payroll_arg`, con sus propias reglas.

## Qué se acepta y qué queda en espera

Se aceptan arreglos y mejoras de lo que ya está hecho: errores, pantallas, textos, documentación y tests.

Queda **en espera** todo lo que adelante una fase que no empezó o está pausada (4, 5 y 6), y lo que figura en
espera en este archivo. Si tu cambio toca algo de eso, decilo en la descripción del PR. Se revisa igual, pero no
se mergea hasta que esa fase se defina. No lo mezcles con otro cambio.

En este repo:

- No se suben datos de conexión al reloj (servidor, usuario, clave): se cargan en Ajustes, nunca en el código.

## Datos personales: nunca

- No pongas datos reales de ninguna persona en código, tests, datos de ejemplo, capturas, commits ni en la
  descripción del PR: ni nombres, ni CUIL o DNI, ni legajos, ni datos de salud o sueldos. Usá datos inventados.
- No le pases a una IA exportaciones de la app, planillas ni listados con datos reales.

## Cómo armar el PR

1. Hacé un fork del repo y una rama desde `main`. El PR va contra `main`.
2. Un tema por PR, chico, y un commit por cambio. Los mensajes van en castellano, con la etiqueta de Odoo:
   `[FIX] hr_crucianelli_attendance: …`, `[IMP] hr_crucianelli_attendance: …`, `[ADD] hr_crucianelli_attendance: …`.
3. Cada cambio de comportamiento lleva su test. Los tests tienen que pasar (comando en el README) y el CI tiene que
   quedar en verde.
4. Si cambia algo que ve RR. HH., actualizá la documentación que lo explica.
5. Completá la plantilla del PR: fase, qué cambia y por qué, y cómo lo probaste.

Al mergear, el cambio llega solo al Odoo de pruebas de RR. HH. Por eso cada PR se revisa antes, sin apuro.

## Código

- Odoo 19 Community. Antes de escribir algo propio, buscá si el estándar de Odoo o un módulo de OCA ya lo hace.
- Todo modelo nuevo lleva sus permisos y su regla multiempresa. `sudo()` solo cuando no hay otra forma, con el
  motivo en el docstring.
- Los textos de pantalla y la documentación, en castellano.
