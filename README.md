# Escaparate textil

Herramienta CLI para preparar y publicar productos de textil de hogar en un
escaparate online. Procesa fotografías localmente, propone datos de catálogo con
un modelo multimodal de Microsoft Foundry y exige revisión humana antes de
permitir una publicación.

El proyecto está diseñado para que las operaciones con efectos externos sean
explícitas: la extracción simulada no llama a Foundry, la subida normal es un
simulacro y la publicación requiere `--real`.

## Funcionalidades

- Eliminación local del fondo, recorte, enderezado conservador y exportación
  WebP cuadrada con `rembg`, Pillow y OpenCV.
- Extracción de nombre, marca, SKU, descripción y categoría desde las fotos
  mediante Microsoft Foundry y salidas estructuradas.
- Catálogo CSV UTF-8 compatible con Excel, copia de seguridad y protección
  contra inyección de fórmulas.
- Validación y aprobación humana antes de subir productos.
- Manifiesto con hashes del CSV y de las imágenes para impedir publicar un
  lote modificado después de su confirmación.
- Automatización web con Playwright, modo ensayo sin guardar y registro local
  para reducir el riesgo de duplicados.

## Flujo general

```text
input/<id>/ fotos
      │
      ├── Fase 1: procesar imágenes ──> output/<id>/*.webp
      │
      ├── Fase 2: extraer atributos ──> catalogo.csv
      │
      ├── Fase 3: revisar, validar y confirmar ──> output/lote_listo.json
      │
      └── Subir: simulacro, ensayo o publicación real
```

La segmentación de imágenes se ejecuta localmente. Foundry se usa para la
catalogación multimodal; no se necesita crear un agente, índice vectorial ni
despliegue de embeddings para este flujo.

## Estructura del proyecto

```text
.
├── main.py          CLI y orquestación
├── config.py        configuración y validación de variables
├── models.py        categorías y modelos de datos Pydantic
├── imagen.py        procesamiento y evaluación heurística de fotos
├── extractor.py     integración con Foundry y generación del catálogo
├── catalogo.py      lectura/escritura CSV compatible con Excel
├── hitl.py          validación, confirmación y sello del lote
├── uploader.py      simulacro y automatización web con Playwright
├── tests/           pruebas automatizadas
├── input/<id>/      fotos originales, una carpeta por producto
├── output/<id>/     fotos procesadas y metadatos de procesamiento
└── catalogo.csv     catálogo generado y revisado
```

## Requisitos

- Python 3.12 o superior.
- Dependencias de `requirements.txt`.
- Para extracción real: suscripción y proyecto de Microsoft Foundry, un
  despliegue de modelo compatible y permisos para usarlo.
- Para automatizar la tienda: Chromium instalado mediante Playwright y acceso
  al formulario web de destino.

Las imágenes HEIC no están soportadas; expórtalas a JPG o PNG antes de
procesarlas. La primera ejecución de `rembg` puede descargar el modelo de
segmentación (aproximadamente 180 MB).

## Instalación

Desde la raíz del proyecto:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
```

Para autenticarse en Azure desde el equipo local:

```bash
az login
```

La identidad autenticada debe tener permisos para invocar el despliegue de
Foundry (por ejemplo, el rol **Foundry User**, según la configuración del
proyecto). No guardes secretos en el repositorio.

Para automatización web, instala el navegador de Playwright:

```bash
playwright install chromium
```

## Configuración

Edita `.env`. No publiques este archivo ni sus credenciales.

### Microsoft Foundry

```dotenv
FOUNDRY_PROJECT_ENDPOINT=https://<recurso>.services.ai.azure.com/api/projects/<proyecto>
FOUNDRY_MODEL_DEPLOYMENT=<nombre-del-despliegue>
```

El despliegue debe admitir imágenes y Structured Outputs/JSON Schema mediante
la API que usa el proyecto. `FOUNDRY_MODEL_DEPLOYMENT` es el nombre del
despliegue, no necesariamente el nombre comercial del modelo. La región,
disponibilidad, cuota y precio dependen de la suscripción y del modelo elegido.

### Tienda de destino

```dotenv
WEB_LOGIN_URL=https://<tu-tienda>/login
WEB_EMAIL=
WEB_PASSWORD=
WEB_HEADLESS=false
```

Si `WEB_EMAIL` y `WEB_PASSWORD` quedan vacíos, se puede iniciar sesión a mano
en la ventana visible. Para ejecución headless, el código exige que ambas
credenciales estén definidas. Otros ajustes disponibles incluyen
`WEB_IMAGE_FORMAT` (`webp` o `jpeg`), `WEB_TIMEOUT_S` y `WEB_SUCCESS_TEXT`.

### Ajustes útiles

| Variable | Valor por defecto | Uso |
|---|---:|---|
| `INPUT_DIR` | `input` | Carpeta de fotos originales |
| `OUTPUT_DIR` | `output` | Carpeta de resultados |
| `CSV_PATH` | `catalogo.csv` | Ruta del catálogo |
| `CSV_DELIMITER` | `;` | Separador CSV (`;` o `,`) |
| `MAX_IMAGES_PER_CALL` | `8` | Máximo de imágenes enviadas por producto |
| `IMAGE_DETAIL` | `high` | Detalle de imagen (`low`, `high` o `auto`) |
| `REMBG_MODEL` | `isnet-general-use` | Modelo local de segmentación |
| `CANVAS_SIZE` | `1200` | Tamaño del lienzo cuadrado |
| `BACKGROUND_COLOR` | `#FFFFFF` | Color del fondo |
| `OCCUPANCY` | `0.83` | Proporción del lado mayor ocupada por el producto |
| `WEB_IMAGE_FORMAT` | `webp` | Formato de imágenes enviado a la tienda |

Ver `.env.example` para la lista completa de opciones de imagen, calidad y web.

## Preparar y ejecutar

### 1. Comprobar el proyecto

Instala las herramientas de desarrollo si aún no están disponibles en el
entorno virtual y ejecuta las comprobaciones:

```bash
python -m pip install pytest ruff mypy
pytest
ruff check .
mypy *.py
```

Las pruebas usan sustitutos para Foundry y, en el caso web, una tienda local
falsa. No requieren credenciales de Azure ni publican productos.

### 2. Añadir fotografías

Crea una carpeta por producto. El nombre de la carpeta pasa a ser su
`id_producto`:

```text
input/
├── toalla-azul/
│   ├── 01-frontal.jpg
│   └── 02-etiqueta.jpg
└── funda-colchon/
    ├── 01-producto.png
    └── 02-etiqueta.png
```

Formatos admitidos: JPG/JPEG, PNG, WebP, BMP y TIFF. Las imágenes se ordenan
por nombre de archivo. Usa identificadores estables y evita mezclar fotos de
productos diferentes en la misma carpeta.

### 3. Procesar imágenes

```bash
python main.py procesar
```

Se crean imágenes WebP en `output/<id>/` y metadatos `_proceso.json`. El
programa informa de posibles problemas como producto demasiado pequeño,
fragmentación, inclinación alta o contacto con los bordes. `visual_ok` se basa
en heurísticas: **no garantiza** que todos los píxeles sean correctos. Revisa
visualmente cada foto de salida antes de aprobar el producto.

Para procesar solo algunos identificadores:

```bash
python main.py procesar --solo toalla-azul funda-colchon
```

### 4. Extraer datos

Para probar el flujo sin Azure ni coste de inferencia:

```bash
python main.py todo --simular
```

Los valores generados son datos de prueba, no información real del producto:
**no los publiques**. Si ya existe un catálogo con filas reales, el extractor
conserva las filas editadas; usa un entorno de prueba separado para ensayar y
evita `--forzar` sobre datos que quieras conservar.

Para llamar a Foundry:

```bash
python main.py extraer
```

`todo` ejecuta primero el procesamiento de imágenes y después la extracción.
`extraer` reutiliza las imágenes procesadas existentes. Ambos comandos
admiten `--solo <id...>`.

La extracción realiza una petición por producto, envía como máximo
`MAX_IMAGES_PER_CALL` imágenes y guarda el CSV tras cada producto. Ante fallos
de extracción, la fila queda marcada con `ERROR_EXTRACCION` para revisión y
puede reintentarse con `extraer`. `--forzar` vuelve a extraer filas existentes
y puede sobrescribir cambios manuales; se crea una copia `catalogo.csv.bak`.

#### Error 429 de Foundry

Un mensaje `429` con texto como `exceeded token rate limit` indica que se ha
alcanzado un límite de capacidad/cuota del despliegue, no necesariamente que
las credenciales o las fotos sean incorrectas. El cliente reintenta
automáticamente; evita lanzar muchos procesos en paralelo.

Puedes reducir el consumo por petición en `.env`:

```dotenv
MAX_IMAGES_PER_CALL=1
IMAGE_DETAIL=low
```

Esto solo reduce las imágenes enviadas y su nivel de detalle; **no aumenta la
cuota asignada**. Con `MAX_IMAGES_PER_CALL=1` se analiza solo la primera foto,
así que asegúrate de que sea representativa. Si el 429 persiste, revisa en
Foundry la cuota y TPM asignados al despliegue específico y solicita más cuota
o considera otro despliegue compatible y disponible en tu región. Tras
resolverlo, reintenta solo el producto fallido, por ejemplo:

```bash
python main.py extraer --solo toalla-azul
```

### 5. Revisar el catálogo y las imágenes

Abre `catalogo.csv` en una hoja de cálculo y revisa **manualmente** cada
producto y sus imágenes. Comprueba nombre, marca, SKU, descripción, categoría,
orden y rutas de las imágenes. Verifica que las afirmaciones de la descripción
estén respaldadas por las fotos o la etiqueta; el modelo puede equivocarse o
inferir datos no suficientemente visibles.

El CSV incluye estas columnas:

| Columna | Significado |
|---|---|
| `id_producto` | Identificador de la carpeta de entrada |
| `sku` | Referencia extraída; si no se ve, se usa el ID como referencia local |
| `nombre`, `marca`, `descripcion`, `categoria` | Atributos propuestos por el modelo |
| `imagenes` | Rutas relativas separadas por `\|`, en el orden de envío |
| `visual_ok` | Resultado heurístico del procesamiento de imágenes |
| `needs_review` | Indica que una persona debe revisar la fila |
| `aprobado_subida` | Decisión explícita de permitir la publicación |
| `motivos_revision` | Avisos, dudas o error de extracción |

Para incluir un producto en el lote se requieren **ambas** condiciones:

```text
needs_review=False
aprobado_subida=True
```

`validar` no aprueba productos ni evalúa la veracidad comercial de los campos.
El programa confía en las dos marcas anteriores; solo una persona que haya
revisado realmente los datos y las imágenes debe cambiarlas. Guarda el archivo
como CSV UTF-8 y cierra Excel u otra hoja de cálculo antes de continuar.

### 6. Validar y confirmar

```bash
python main.py validar
```

Comprueba duplicados, categorías, SKU en notación científica, rutas de imagen
y campos obligatorios de los productos aprobados. Muestra los productos en
cuatro grupos: listos, requieren revisión, sin aprobar y errores. **Cero
errores no significa que haya productos listos**: comprueba también los grupos
pendientes.

Corrige los errores y vuelve a ejecutar `validar`. Cuando el listado de
**LISTOS PARA SUBIR** contenga exactamente los productos que ya revisaste:

```bash
python main.py confirmar
```

El comando vuelve a validar, muestra el resumen y solicita escribir `SI` o
`SÍ`. Si no hay errores y existe al menos un producto listo, crea
`output/lote_listo.json`. Este manifiesto guarda hashes del CSV y de las
imágenes; no contiene las imágenes. **Confirmar no publica nada.** Si cambias
el CSV o cualquiera de las imágenes confirmadas, tendrás que revisar y
confirmar de nuevo.

### 7. Ensayar y publicar

Primero, simulacro en consola sin abrir el navegador ni publicar:

```bash
python main.py subir
```

Después, ensayo con el primer producto: abre el formulario, lo rellena y no
pulsa Guardar.

```bash
python main.py subir --ensayo
```

Revisa en el navegador los campos, la categoría seleccionada y el orden de las
fotos. Si el ensayo es headless no habrá ventana para comprobar visualmente;
para la primera prueba se recomienda `WEB_HEADLESS=false`.

Publica un único producto y verifícalo manualmente en la tienda:

```bash
python main.py subir --real --limite 1
```

Comprueba el producto en la web y el registro local:

```bash
python -m json.tool output/subidas.json
```

El registro debe mostrar su estado como `"subido"`. Si aparece `"dudoso"`, el
formulario pudo haberse guardado aunque el programa no pudiera confirmar el
resultado: comprueba primero la web y no reintentes a ciegas.

Solo después de verificar el primer producto, publica el resto del lote:

```bash
python main.py subir --real
```

La subida se detiene ante el primer fallo. Las capturas, cuando se pueden
guardar, se encuentran en `output/capturas/`:

```bash
ls -lah output/capturas/
```

En un escritorio Linux puedes abrir esa carpeta con `xdg-open
output/capturas/`. El SKU no se envía porque el formulario web integrado no
tiene un campo para él. La automatización depende de los textos/localizadores
del formulario; si la web cambia, habrá que actualizar los localizadores en
`uploader.py`.

## Comandos CLI

```bash
python main.py --help
python main.py procesar [--solo ID ...]
python main.py extraer [--simular] [--forzar] [--solo ID ...]
python main.py todo [--simular] [--forzar] [--solo ID ...]
python main.py validar
python main.py confirmar
python main.py subir [--ensayo | --real] [--solo ID ...] [--limite N]
python main.py subir --real --reintentar ID ...
```

`--reintentar` está pensado únicamente para productos marcados como dudosos
que hayas comprobado que **no** existen en la web. `--ensayo` y `--real` son
mutuamente excluyentes; sin ninguno, `subir` realiza el simulacro.

## Lista previa a producción

Antes de ejecutar `subir --real`:

1. Ejecuta `pytest`, `ruff check .` y `mypy *.py`.
2. Comprueba que cada producto tenga todas sus fotos en `input/<id>/`.
3. Ejecuta `python main.py procesar`.
4. Revisa visualmente todas las imágenes de `output/<id>/`.
5. Ejecuta `python main.py extraer` (no uses datos simulados para publicar).
6. Revisa y corrige manualmente `catalogo.csv`, incluyendo imágenes y datos.
7. Marca solo los productos revisados con `needs_review=False` y
   `aprobado_subida=True`.
8. Ejecuta `python main.py validar` hasta resolver los errores y confirma que
   el grupo **LISTOS PARA SUBIR** sea el esperado.
9. Ejecuta `python main.py confirmar` y escribe `SI` solo si el lote mostrado
   es correcto.
10. Ejecuta `python main.py subir` como simulacro.
11. Ejecuta `python main.py subir --ensayo` y revisa el formulario.
12. Publica uno con `python main.py subir --real --limite 1`.
13. Comprueba el resultado en la tienda y revisa `output/subidas.json`.
14. Publica el resto con `python main.py subir --real`.
15. Si hay fallos, inspecciona las capturas en `output/capturas/` y verifica
   el estado del producto antes de reintentar.

## Desarrollo

Configuración de herramientas en `pyproject.toml`. Ejecuta las pruebas y
comprobaciones desde la raíz con el entorno virtual activado:

```bash
pytest
ruff check .
mypy *.py
```

Las pruebas cubren el procesamiento geométrico y los fallos de segmentación,
el CSV y la protección de fórmulas, el flujo de revisión y confirmación, la
construcción de peticiones a Foundry con transporte simulado y los escenarios
de subida con una tienda local falsa. No hacen llamadas a Foundry ni publican
en la tienda real.
