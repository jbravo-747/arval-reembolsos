# Clasificador de archivos

Extensión del Panel de reembolsos para lo que llega fuera del correo (WhatsApp, escáner).

- `embudo.html`: artifact https://claude.ai/artifact/EbazgykKVh3npeP7gyHuT3 (capacidades db, user, sample, downloads).
  Lee cada archivo en el navegador (CFDI, capa de texto del PDF con pdf.js, OCR local con Tesseract), pide a Claude tipo,
  fecha y asegurado, y pregunta a Lau cuando no hay confianza alta. Guarda solo metadatos en su base (`entradas`, `altas`,
  `actualizaciones`); `asegurados/lista` y `catalogo/lista` son copia de la base del panel (los sincroniza la rutina, paso 2b).
  Al pulsar «Guardar en OneDrive» descarga `ARVAL_EMBUDO_<lote>.zip` (archivos + `manifiesto.json`).
- `ocr/spa-traineddata.wasm`: diccionario de español de Tesseract (`@tesseract.js-data/spa` 4.0.0_best_int, descomprimido).
  Va con extensión `.wasm` porque el servidor de artifacts no sirve `.traineddata`. No está en git: se baja con
  `curl -L https://cdn.jsdelivr.net/npm/@tesseract.js-data/spa@1.0.0/4.0.0_best_int/spa.traineddata.gz | gzip -d > ocr/spa-traineddata.wasm`.
  Al republicar: `files: {"ocr/spa-traineddata.wasm": ...}` con `root` en esta carpeta.
- `agente.py` → `ArvalClasificador.exe`: en la PC de Lau vigila Descargas y acomoda cada paquete en la carpeta Arval sincronizada
  con OneDrive (`reembolsos/embudo.py`: evento abierto a 10 días o nuevo, nombre `AAAAMMDD_TIPO_nn`, `_Por identificar`,
  nunca sobrescribe). Registro en `Arval/_Embudo/registro.jsonl`. Doble clic abre la configuración.

Compilar (PyInstaller instalado en `D:\Arval\_herramientas\pyi`, porque C: está lleno):

```bash
cd D:/Arval/arval-reembolsos/embudo
PYTHONPATH=D:/Arval/_herramientas/pyi TMP=D:/Arval/_herramientas/tmp PYINSTALLER_CONFIG_DIR=D:/Arval/_herramientas/pyicfg python -m PyInstaller --noconfirm --onefile --windowed --name ArvalClasificador --paths .. --distpath dist --workpath build --specpath build --exclude-module pymupdf --exclude-module fitz --exclude-module markitdown --exclude-module winocr --exclude-module PIL --exclude-module openpyxl --exclude-module numpy --exclude-module requests agente.py
```

## Manual

`manual/manual.html`: artifact https://claude.ai/artifact/2HwMdE6hMMp6v8NzNZfPH2 (manual de uso con capturas, datos inventados).
Las capturas no están en git: se regeneran con `python -I manual/generar_capturas.py` (Chrome sin ventana) y
`python manual/capturar_programa.py` (ventana del .exe con Pillow; sin `-I` porque Pillow está en los paquetes de usuario).
Al republicar: `files` con `img/*.png` y `root` en `embudo/manual`.

El manual también va **dentro del clasificador** (botón «Manual»): al republicar `embudo.html`, incluir en `files`
`manual/manual.html` y `manual/img/*.png` (root `embudo`). PDF: `python -I manual/generar_pdf.py` -> `manual/Manual_Clasificador_Arval.pdf`
(fuera de git, `*.pdf`).

`registro_a_entradas.py`: pasa `Arval/_Embudo/registro.jsonl` (lo que el agente colocó) a confirmaciones para la colección
`entradas` (estado `colocado` + `destino`), con lo que el historial abre el archivo exacto. Lo aplica la rutina (paso 2b) o una sesión.

## Relación de gastos

Al acomodar documentos de un asegurado, el agente arma o completa `<Cartera>/<Asegurado>/RELACION DE GASTOS.xlsx`
(`reembolsos/relacion_gastos.py`) con el formato que Lau llevaba a mano: una fila por factura con reclamación, concepto,
factura, fecha, monto, fecha de ingreso, folio y fecha del finiquito, estatus y lo pagado. Fuentes: los CFDI XML de la carpeta
(los lee el agente) y el campo `relacion` del manifiesto (lo que el clasificador leyó con Claude de facturas PDF, solicitudes y
finiquitos: folios, fechas, montos, estatus y la descripción de los conceptos de cada factura, que solo se escribe en la
relación del expediente y no se guarda en el historial ni en el registro). PADECIMIENTO nunca se llena. Nunca pisa una celda con
valor (las diferencias van a OBSERVACIONES); una relación hecha a mano se copia antes a `_Respaldo relación`; si el Excel
está abierto queda en `_Embudo/relaciones_pendientes` y se reintenta. Para una carpeta que ya existe:
`python cli.py relacion "<carpeta del asegurado>"` (solo con sus XML). El agente se compila con `--hidden-import openpyxl`.

## Campos de la base que vienen de revisiones (no se regeneran)

`asegurados/lista` (clasificador) y `buscador/lista` (panel) llevan campos confirmados a mano que **no salen del Excel**
de `cli.py cargar-asegurados`: `alias` (otras formas del nombre: la carpeta de Lau, nombre de soltera/casada),
`afectados` + `tipo: "Empresa"` (empresa > alumno o trabajador afectado), `no_relacionados` (personas que no son
dependientes), `archivar_en` (los documentos de esta persona se archivan en la carpeta de otra) y los duplicados ya
unidos. **No regeneres esas listas desde el Excel sin conservarlos**; las revisiones aplicadas están en
`trabajo/correcciones_sayer/` (antes/después).

## Estructura en Arval

`<Cartera o grupo>/<Asegurado>/<AAAA-MM_Siniestro N | AAAA-MM_Expediente AAAAMMDD>/AAAAMMDD_TIPO_nn.ext`; en empresas
`<Cartera>/<Empresa>/<Afectado>/<siniestro o evento>/...` y sus documentos propios en `<Empresa>/_Póliza de grupo`.
El número de siniestro lo lee el clasificador (reglas y Claude); un evento abierto sin número lo toma al llegar.
