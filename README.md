# Sistema de captura y cotizaciones
**Geotecnia Control de Calidad y Construcciones S.A. de C.V.**

Aplicación web en Python (Flask + SQLite). No requiere instalar nada más que Flask.

## Arranque

```bash
python -m venv venv
venv\Scripts\activate          # Windows   (Linux/Mac: source venv/bin/activate)
pip install -r requirements.txt
python app.py
```

Abre http://127.0.0.1:5000

La **primera vez** que arranca crea `geotecnia.db` y muestra en la terminal una contraseña
temporal por usuario. Anótalas: no se vuelven a mostrar y cada usuario debe cambiarla
en su primer ingreso. Si las pierdes, borra `geotecnia.db` (solo si aún no hay datos) y vuelve a arrancar.

## Logo de la empresa
Se incluye un logo provisional (`static/img/logo.svg`). Para usar el real, copia tu archivo como
**`static/img/logo.png`** (o `logo.jpg`; cuadrado, fondo transparente o blanco). El sistema lo toma automáticamente
en el login y en el menú; no hay que tocar código.

## Perfiles y permisos

| Usuario | Perfil | Cotizaciones | Captura | Especímenes | Inventario |
|---|---|---|---|---|---|
| `monica`  | Cotizaciones e inventario | Crear, editar, guardar | Agregar información | Ver | Ver y registrar uso/asignación |
| `amadeo`  | Supervisor | Solo ver | Validar, comentar, corregir | Ver | Solo ver (+ bitácora) |
| `pedro`   | Captura de datos | — | Solo capturar (sus registros) | — | — |
| `eduardo` | Cotizaciones | Crear, editar | — | — | — |
| `tere`    | Consulta | — | — | Solo ver | — |
| `erika`   | Seguimiento | — | — | Editar y dar seguimiento | — |
| `marisol` | Registro de obras | — | — | — | — |

**Obras:** todos los perfiles ven el panel y el listado de obras (permiso `obra_ver`); solo `marisol` puede darlas de alta y editarlas (`obra_edit`).
**Mi perfil:** cada usuario ve su puesto, las funciones de su perfil, el panel de obras y a qué módulos tiene acceso. Los puestos se definen en `USUARIOS_INICIALES`.

Los permisos están en el diccionario `ROLES` de `app.py`; para cambiarlos basta con editar ese diccionario.

## Módulo Obras (Manual SIAC 2025, sección 5 · Ficha inicial · Información general)
Campos: No. Licitación, No. Contrato de Obra, fecha de inicio y fin de los trabajos, ejes (subbase/base hidráulica y mezclas asfálticas),
año de licitación, estado, residencia, contrato de verificación, empresa de control de calidad, status de verificación, status de control
de calidad, carretera, tramo y descripción. Carretera y tramo se eligen de una lista o se agregan con “+ Nueva…”.
Estatus: Capturada, Proceso de construcción, Suspendida, Terminada, No aplica. Las tarjetas del panel cuentan por status de verificación.

## Actualizar una base existente
Al arrancar con `python app.py` se agregan solos las tablas de obras, la columna `puesto` y los usuarios que falten (Marisol);
la terminal muestra su contraseña temporal. Los usuarios y datos que ya existían no se tocan.

## Flujo
1. **Cotización** (Mónica/Eduardo): número automático `COT-AAAA-0001`; lleva uno o más conceptos y cada concepto indica cuántos cilindros. Calcula subtotal, IVA 16 % y total.
2. **Captura** (Pedro): registra cada espécimen ligado a una cotización con las columnas de la hoja de ensayes. Clave = `Informe-Ensaye` (ej. `016/26-3-1`), edad en días y promedios de diámetro/altura se calculan solos.
3. **Validación** (Ing. Amadeo): *Validar* o *Devolver a corrección* con comentario. Al corregir, el registro regresa a revisión. Un registro validado ya no lo edita quien lo capturó.
4. **Seguimiento** (Erika): pendiente de ensaye → ensayado → informe emitido. La Ing. Tere consulta el estado.
5. **Inventario** (Mónica): entradas, uso y asignación de material a una cotización; no permite sacar más de la existencia; alerta de mínimo.

## Seguridad incluida
Contraseñas con hash, cambio obligatorio en primer ingreso, token CSRF en todos los formularios,
cookies de sesión HttpOnly, bitácora de acciones y llave de sesión generada localmente (`.secret_key`, no la compartas).

## Antes de usarlo en internet
Esta versión corre con el servidor de desarrollo de Flask. Para uso real en la oficina o en internet:
sírvela con `waitress` (`pip install waitress`, `waitress-serve --port 5000 app:app`) detrás de HTTPS, y haz respaldos
periódicos de `geotecnia.db`.

## Estructura
```
app.py              rutas, permisos y base de datos
templates/          pantallas (HTML)
static/css/app.css  estilos
static/img/         logo
```

