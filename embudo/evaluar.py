"""Banco de prueba del clasificador contra expedientes que Lau ya ordenó a mano.

Lee cada archivo de <referencia>/<Asegurado>/... (capa de texto del PDF y OCR de Windows en páginas escaneadas, hasta 15 páginas
y la última si no apareció nadie), decide con las MISMAS reglas que embudo.html (sin mirar la carpeta y sin Claude) y compara
con la carpeta donde Lau lo puso.

Regla de datos de salud: del contenido solo se guarda en la caché lo que sirve para identificar a la persona: las secuencias de
palabras que forman nombres de la base, RFC, números (pólizas), palabras de tipo de documento y fechas. Nunca el texto.

Uso:
  python embudo/evaluar.py extraer <referencia> <base.json> <salida>     (lento, reanudable: caché en <salida>/cache.jsonl)
  python embudo/evaluar.py medir   <referencia> <base.json> <salida>     (rápido: usa la caché; escribe reporte.json y detalle.csv)
"""
import csv
import hashlib
import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

PAGINAS = 15
APRENDER = "--sin-aprender" not in sys.argv
CONFLICTO_RFC = "nombre" if "--rfc-nombre" in sys.argv else "pregunta"
EXTENSIONES = {".pdf", ".jpg", ".jpeg", ".png", ".xml", ".docx", ".dcm", ".xlsx", ".pptx", ".eml", ".htm", ".html"}
SEPARADOR = "QXQ"   # corta secuencias de nombres para que no se unan entre sí
PARTICULAS = {"DE", "LA", "DEL", "LOS", "LAS", "Y", "MA", "MARIA", "DA", "DAS", "DO", "DOS", "DI", "VAN", "VON"}
PALABRAS_VACIAS = {"DE", "DEL", "LA", "LAS", "LOS", "Y", "EL", "SA", "CV", "SAPI", "S", "A", "C", "V"}
PALABRAS_COMUNES = set(("ASI COMO DE LA EL LOS LAS Y PARA POR CON DEL AL EN QUE SE SU SUS UN UNA NO SI ES LO MAS PERO SIN SOBRE ENTRE "
                        "HASTA DESDE TODO TODOS DICHO DICHA DATOS NOMBRE FECHA FIRMA PAGO TOTAL PERDIDA CLIENTE ASEGURADO ASEGURADA TITULAR "
                        "POLIZA SEGURO GASTOS MEDICOS MAYORES CANDIDATO REEMBOLSO FACTURA RECIBO CUENTA BANCO MONTO IMPORTE PACIENTE HOSPITAL "
                        "AVISO DAR NOTARIA PUBLICA AGENTE ASEGURADORA TRAMITE EPISODIO PERSONA FISICA FTSICA MORAL DEDUCIBLE COASEGURO "
                        "CLAVE PROD SERV").split())
# Palabras que nunca son parte de un nombre de persona (servicios, lugares, empresas, formularios)
NO_NOMBRE = PALABRAS_COMUNES | set(("CANCER CENTER TEC CASO CODIGO CLIENTE CONTRATO TARJETA CIUDAD ESTADO CDMX MEXICO METLIFE GNP AXA "
                                    "SEGUROS AVISO AGENTE HEALTH CARE PLANT FAW SERVICIOS SERVICIO MEDICA MEDICO CLINICA LABORATORIO "
                                    "FARMACIA GRUPO NACIONAL PROVINCIAL ASOCIACION SOCIEDAD ANONIMA CAPITAL VARIABLE BANCO CENTRO "
                                    "INSTITUTO UNIDAD TORRE CALLE COLONIA AVENIDA FEMENINO MASCULINO SEXO ANTECEDENTES DIAGNOSTICO "
                                    "SUCURSAL EDAD NACIMIENTO PARENTESCO TITULAR CONYUGE HIJO HIJA ESPOSA ESPOSO PROCEDIMIENTO CIRUGIA "
                                    "CONSULTA TRATAMIENTO PADECIMIENTO ENFERMEDAD ACCIDENTE URGENCIAS ESTUDIOS RECETA NOTA INFORME "
                                    "ONCOLOGICO ONCOLOGIA TERAPIA SOLICITA PROGRAMACION PADRE MADRE TUTOR QUIMIOTERAPIA RADIOTERAPIA "
                                    "PADECIMIENTOS DIAGNOSTICOS ENFERMEDADES TRATAMIENTOS ESTUDIOS CONSULTAS CIRUGIAS RECLAMACION REEMBOLSO").split())
# Términos médicos comunes (raíces): un «nombre» que los contenga no es una persona
MEDICOS = ("INFART CANCER DIABET CATARAT TIROID FRACTUR HERNI TUMOR ONCOLOG QUIMIO RADIO CARDI NEUMO NEFR RENAL HEPAT GASTR "
           "OFTALM OTORRIN TRAUMA ORTOP GINEC OBSTETR PEDIATR PSIQ NEURO DERMAT UROL ENDOCRIN HIPERT ARTRI OSTEO LEUCEM ANEMI "
           "EMBARAZ PARTO CESARE APENDI VESICUL COLECIST PROSTAT MAMA MASTECT BIOPS ULTRASON TOMOGRAF RESONANC RAYOS SANGRE "
           "COVID INFECC FIEBRE DOLOR LESION QUEMAD CIRUG QUIRUR ANESTES HOSPITAL CLINIC SANATORIO FARMAC MEDICAM").split()
# Personal de Arval (el agente firma los formatos de todos): nunca cuenta como dependiente de nadie
AGENTES = {"ERNESTO ANTONIO ARVIZU VARELA", "ERNESTO ARVIZU VARELA"}
# RFC de aseguradoras: aparecen en sus documentos, nunca son el RFC de un asegurado
RFC_ASEGURADORAS = {"GNP9211244P0", "ASE931116231", "MME920427EM3", "SAT8410245V8", "SMN930802FN9", "QCS931209G49", "MTE440316E54"}
# Empresas contratantes de las pólizas de grupo: aparecen en todos sus documentos, no compiten como asegurado
EMPRESAS_GRUPO = ["SAYER LACK", "BANCO DE ALIMENTOS", "BANCOS DE ALIMENTOS", "BAMX"]
TIPO_POR_PALABRA = [("FORMATO DE AVISO", "Formato de reclamación"), ("AVISO DE ACCIDENTE", "Formato de reclamación"),
                    ("SOLICITUD DE REEMBOLSO", "Formato de reclamación"), ("FORMATO DE RECLAMACION", "Formato de reclamación"),
                    ("RECETA", "Receta"), ("INFORME MEDICO", "Informe médico"), ("NOTA MEDICA", "Informe médico"),
                    ("RESULTADO", "Estudio o resultado"), ("LABORATORIO", "Estudio o resultado"), ("ESTUDIO", "Estudio o resultado"),
                    ("RADIOLOG", "Estudio o resultado"), ("FINIQUITO", "Finiquito o dictamen"), ("DICTAMEN", "Finiquito o dictamen"),
                    ("ENDOSO", "Operación de seguro (no reembolso)"), ("CARATULA", "Operación de seguro (no reembolso)"),
                    ("RECLAMACION", "Formato de reclamación"), ("FACTURA", "Factura PDF"), ("CFDI", "Factura PDF")]


def normaliza(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").upper()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]+", " ", s)).strip()


def fichas(n):
    return [w for w in normaliza(n).split() if len(w) >= 3 and w not in PALABRAS_VACIAS]


def variantes(nombre):
    t = normaliza(nombre).split()
    v = [" ".join(t)]
    if len(t) == 2:
        v.append(" ".join([t[1], t[0]]))
    if len(t) >= 3:
        v.append(" ".join(t[-2:] + t[:-2]))
    return v


def nombre_de_persona(p):
    t = [w for w in normaliza(p).split() if w not in PARTICULAS]
    return len(t) >= 2 and all(len(w) >= 3 and w not in PALABRAS_COMUNES and w not in globals().get("NO_NOMBRE", ())
                               and not any(w.startswith(m) for m in globals().get("MEDICOS", ())) for w in t)


# ---------- Base (igual que prepararBase en embudo.html) ----------
def preparar_base(lista):
    base = []
    for a in lista:
        if any(f" {e} " in f" {normaliza(a.get('nombre'))} " or f" {e} " in f" {normaliza(a.get('cliente'))} " for e in EMPRESAS_GRUPO):
            continue
        if normaliza(a.get("nombre")) in AGENTES or normaliza(a.get("cliente")) in AGENTES:   # el agente firma todo: su RFC tampoco identifica
            continue
        cortos = variantes(a["cliente"]) if a.get("cliente") and normaliza(a["cliente"]) != normaliza(a["nombre"]) and len(fichas(a["cliente"])) >= 2 else []
        t = normaliza(a["nombre"]).split()
        nom_ape = [" ".join(x) for x in (([t[-1], t[0]], [t[0], t[1]]) if len(t) >= 3 else ()) if all(len(w) >= 3 and w not in PARTICULAS for w in x)]
        personas = [p if isinstance(p, str) else p.get("nombre", "") for p in a.get("personas") or []]
        alias = [v for n in a.get("alias") or [] for v in variantes(n)]   # otras formas del nombre aprendidas (cuentan como nombre completo)
        base.append({**a, "_nombres": variantes(a["nombre"]) + cortos + alias, "_nomApe": nom_ape, "_tokens": fichas(a["nombre"]),
                     "_rfc": "" if normaliza(a.get("rfc")).replace(" ", "") in RFC_ASEGURADORAS else normaliza(a.get("rfc")).replace(" ", ""),
                     "_personas": [{"nombre": p, "_ns": variantes(p), "_tokens": fichas(p)} for p in personas if nombre_de_persona(p) and normaliza(p) not in AGENTES],
                     "_afectados": [{"nombre": x, "_ns": variantes(x), "_tokens": fichas(x)} for x in (a.get("afectados") or [])],
                     "_polizas": [x for x in (normaliza(p if isinstance(p, str) else p.get("poliza", "")).replace(" ", "") for p in a.get("polizas") or []) if len(x) >= 5]})
    # Una póliza registrada en 2 o más asegurados (la del grupo) no identifica a nadie
    from collections import Counter as _C
    comunes = {p for p, n in _C(p for a in base for p in set(a["_polizas"])).items() if n > 1}
    for a in base:
        a["_polizas"] = [p for p in a["_polizas"] if p not in comunes]
    return base


def vocabulario(base):
    """Palabras de nombres de PERSONAS (asegurados y dependientes que parecen nombres). Los dependientes con cualquier
    término médico o de formulario se descartan (nombre_de_persona), así la huella nunca guarda otra cosa."""
    voc = set(PARTICULAS)
    for a in base:
        for n in [a["nombre"], a.get("cliente")] + [p["nombre"] for p in a["_personas"]]:
            if n and nombre_de_persona(n):
                voc.update(w for w in normaliza(n).split() if w in PARTICULAS or (len(w) >= 3 and w not in NO_NOMBRE))
    return {w for w in voc if w}


def coincidencias(texto, base):
    N = " " + normaliza(texto) + " "
    for ag in AGENTES:   # el agente firma todos los formatos: su nombre no identifica a nadie
        for v in variantes(ag):
            N = N.replace(f" {v} ", f" {SEPARADOR} ")
    sin_esp = N.replace(" ", "")
    palabras = set(N.split())
    por = {}

    def anota(a, score, razon, afectado=None):
        k = a.get("cliente")
        if not k:
            return
        prev = por.get(k)
        if not prev or prev["score"] < score or (prev["score"] == score and afectado and not prev.get("afectado")):
            por[k] = {"cliente": k, "cartera": a.get("cartera"), "score": score, "razon": razon, "afectado": afectado or (prev or {}).get("afectado")}
        elif afectado and not prev.get("afectado"):
            prev["afectado"] = afectado
    for a in base:
        if len(a["_rfc"]) >= 12 and a["_rfc"] in sin_esp:
            anota(a, 100, "RFC")
        if len(a["_tokens"]) >= 2 and any(f" {v} " in N for v in a["_nombres"]):
            anota(a, 92, "nombre completo del asegurado")
        elif len(a["_tokens"]) >= 2 and all(w in palabras for w in a["_tokens"]):
            anota(a, 78, "todas las palabras del nombre")
        elif any(f" {v} " in N for v in a["_nomApe"]):
            anota(a, 70, "nombre y primer apellido")
        elif len(a["_tokens"]) >= 3 and sum(w in palabras for w in a["_tokens"]) >= len(a["_tokens"]) - 1:
            anota(a, 55, "nombre casi completo")
        for p in a["_polizas"]:
            if p in palabras or (p in sin_esp and len(p) >= 8):
                anota(a, 85, "póliza")
        for p in a.get("_afectados", []):   # empresa > alumno o trabajador afectado
            if len(p["_tokens"]) >= 2 and any(f" {v} " in N for v in p["_ns"]):
                anota(a, 92, "afectado", p["nombre"])
            elif len(p["_tokens"]) >= 3 and all(w in palabras for w in p["_tokens"]):
                anota(a, 78, "afectado", p["nombre"])
        for p in a["_personas"]:
            if len(p["_tokens"]) >= 2 and any(f" {v} " in N for v in p["_ns"]):
                anota(a, 80, "relacionado")
            elif len(p["_tokens"]) >= 3 and all(w in palabras for w in p["_tokens"]):
                anota(a, 65, "relacionado")
    return sorted(por.values(), key=lambda x: -x["score"])[:6]


def misma_persona(a, b):
    """Dos registros de la base que son la misma persona: comparten el nombre de pila y uno contiene las palabras del otro
    («FRANCISCO DE LA CRUZ» ⊂ «FRANCISCO JAVIER ISAURO DE LA CRUZ SALAZAR»)."""
    ta, tb = set(fichas(a)), set(fichas(b))
    return len(ta & tb) >= 2 and (ta <= tb or tb <= ta)


GRUPOS_PERSONA = {}   # cliente -> representante (se llena en medir)


def rep(cliente):
    return GRUPOS_PERSONA.get(cliente, cliente)


def decidir(locales):
    """Igual que decidir() de embudo.html sin Claude ni aprendido: (cliente, confianza)."""
    top = locales[0] if locales else None
    otros = [c for c in locales[1:] if not top or rep(c["cliente"]) != rep(top["cliente"])]   # duplicados de la misma persona no compiten
    seg = otros[0] if otros else None
    # El RFC suele ser del TITULAR del contrato (padre, esposo) y el nombre, de la persona del documento (hijo, esposa):
    # Lau archiva por la persona del documento. Si hay RFC de uno y nombre de otro, manda el nombre (opción «nombre») o pregunta.
    if top and top["razon"] == "RFC" and seg and seg["score"] >= 80 and seg["razon"] != "RFC":
        if CONFLICTO_RFC == "nombre":
            return seg["cliente"], "Alta" if seg["score"] >= 90 else "Media"
        return seg["cliente"], "Media"   # pregunta, pero sugiere primero a la persona del documento
    unico = top and (not seg or seg["score"] <= top["score"] - 15 or (top["score"] >= 100 and seg["score"] < 100))
    if top and top["score"] >= 90 and unico:
        return top["cliente"], "Alta"
    # Dependiente registrado (hijo, cónyuge) con su nombre completo y nadie más en el documento: es del titular
    if top and top["score"] == 80 and top["razon"] == "relacionado" and (not seg or seg["score"] < 65):
        return top["cliente"], "Alta"
    if top:
        return top["cliente"], "Media" if top["score"] >= 75 else "Baja"
    return None, "Ninguna"


# ---------- Lectura ----------
def _texto_pdf(ruta, quiere_ultima):
    import pymupdf
    doc = pymupdf.open(ruta)
    n, paginas = doc.page_count, list(range(min(doc.page_count, PAGINAS)))
    out, ocr_pags = [], 0
    for i in paginas:
        t, o = _texto_pagina(doc[i])
        out.append(t); ocr_pags += o
    if doc.page_count > PAGINAS and quiere_ultima("\n".join(out)):
        t, o = _texto_pagina(doc[doc.page_count - 1])
        out.append(t); ocr_pags += o
    doc.close()
    return "\n".join(out), ocr_pags, n


def _texto_pagina(pag):
    t = pag.get_text()
    if len(re.sub(r"\s", "", t)) >= 40:
        return t, 0
    import winocr
    from PIL import Image
    largo = max(pag.rect.width, pag.rect.height) / 72   # pulgadas
    px = pag.get_pixmap(dpi=int(min(300, 3500 / largo)))   # páginas enormes: tope de 3500 px (como el clasificador)
    im = Image.frombytes("RGB", (px.width, px.height), px.samples)
    texto = winocr.recognize_pil_sync(im, "es-MX").get("text", "")
    if len(re.sub(r"[^A-Za-z]", "", texto)) < 30:   # vacía: puede venir girada (como el clasificador, prueba otras rotaciones)
        for giro in (90, 270, 180):
            t = winocr.recognize_pil_sync(im.rotate(giro, expand=True), "es-MX").get("text", "")
            if len(re.sub(r"[^A-Za-z]", "", t)) > len(re.sub(r"[^A-Za-z]", "", texto)):
                texto = t
    return texto, 1


def _texto(ruta, quiere_ultima):
    ext = ruta.suffix.lower()
    if ext == ".pdf":
        return _texto_pdf(ruta, quiere_ultima)
    if ext in (".jpg", ".jpeg", ".png"):
        import winocr
        from PIL import Image
        return winocr.recognize_pil_sync(Image.open(ruta).convert("RGB"), "es-MX").get("text", ""), 1, 1
    if ext == ".xml":
        return ruta.read_text(encoding="utf-8", errors="replace"), 0, 1
    if ext == ".dcm":
        return nombre_dicom(ruta), 0, 1
    if ext == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
        celdas = []
        for ws in wb.worksheets[:5]:
            for fila in ws.iter_rows(max_row=300, max_col=30, values_only=True):
                celdas += [str(v) for v in fila if isinstance(v, str)]
        wb.close()
        return " \n".join(celdas), 0, 1
    if ext == ".pptx":
        import zipfile
        with zipfile.ZipFile(ruta) as z:
            return " ".join(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf-8", "replace")) for n in z.namelist()
                            if n.startswith("ppt/slides/slide") and n.endswith(".xml")), 0, 1
    if ext in (".eml", ".htm", ".html"):
        return re.sub(r"<[^>]+>", " ", ruta.read_text(encoding="utf-8", errors="replace")), 0, 1
    if ext == ".docx":
        import zipfile
        with zipfile.ZipFile(ruta) as z:
            return re.sub(r"<[^>]+>", " ", z.read("word/document.xml").decode("utf-8", "replace")), 0, 1
    return "", 0, 0


def nombre_dicom(ruta):
    """Nombre del paciente del encabezado DICOM (etiqueta 0010,0010), sin librerías: «APELLIDOS^NOMBRES» -> texto."""
    datos = Path(ruta).read_bytes()[:200000]
    for marca, largo_bytes, salto in ((b"\x10\x00\x10\x00PN", 2, 8), (b"\x10\x00\x10\x00", 4, 8)):   # VR explícito / implícito
        i = datos.find(marca)
        while i >= 0:
            n = int.from_bytes(datos[i + salto - largo_bytes:i + salto], "little")
            if 0 < n < 200:
                v = datos[i + salto:i + salto + n].decode("latin-1", "replace").replace("^", " ").replace("=", " ").strip("\x00 ")
                if re.search(r"[A-Za-z]{2}", v):
                    return v
            i = datos.find(marca, i + 1)
    return ""


def huella(texto, voc):
    """Solo lo que identifica: secuencias de palabras de nombres de la base, RFC, números largos, tipo y fechas."""
    N = normaliza(texto)
    corridas, actual = [], []
    def cerrar():
        t = list(actual)
        while t and t[-1] in PARTICULAS:   # «… RAMIREZ DE» -> «… RAMIREZ»
            t.pop()
        while t and t[0] in PARTICULAS and t[0] not in ("MA", "MARIA"):
            t.pop(0)
        if sum(x not in PARTICULAS for x in t) >= 2:   # al menos 2 palabras de nombre reales
            corridas.append(" ".join(t))
    for w in N.split():
        if w in voc:
            actual.append(w)
        else:
            cerrar()
            actual = []
    cerrar()
    rfcs = sorted(set(re.findall(r"\b[A-Z]{3,4}\d{6}[A-Z0-9]{3}\b", N)))
    numeros = sorted({t for t in N.split() if len(t) >= 5 and sum(c.isdigit() for c in t) >= 5})[:200]
    tipo = next((t for p, t in TIPO_POR_PALABRA if re.search(r"\b" + p, N)), "Otro")
    return {"corridas": sorted(set(corridas)), "rfcs": rfcs, "numeros": numeros, "tipo": tipo, "letras": len(re.sub(r"[^A-Z]", "", N)),
            "grupo_sayer": bool(re.search(r"\bSAYER\b", N))}


def texto_de_huella(h):
    return f" {SEPARADOR} ".join(h.get("corridas", []) + h.get("rfcs", []) + h.get("numeros", []))


def archivos(referencia):
    for p in sorted(Path(referencia).rglob("*")):
        if p.is_file() and p.suffix.lower() in EXTENSIONES:
            rel = p.relative_to(referencia)
            if len(rel.parts) >= 2:
                yield p, rel


def extraer(referencia, base_json, salida):
    base = preparar_base(json.load(open(base_json, encoding="utf-8"))["asegurados"])
    voc = vocabulario(base)
    salida = Path(salida); salida.mkdir(parents=True, exist_ok=True)
    cache = salida / "cache.jsonl"
    hechos = set()
    if cache.exists():
        for l in cache.open(encoding="utf-8"):
            hechos.add(json.loads(l)["ruta"])
    pendientes = [(p, r) for p, r in archivos(referencia) if r.as_posix() not in hechos]
    print(f"{len(hechos)} en caché, {len(pendientes)} por leer", flush=True)
    t0 = time.time()
    with cache.open("a", encoding="utf-8") as fh:
        for k, (p, rel) in enumerate(pendientes, 1):
            try:
                quiere = lambda txt: not (coincidencias(texto_de_huella(huella(txt, voc)), base)[:1] and coincidencias(texto_de_huella(huella(txt, voc)), base)[0]["score"] >= 90)
                texto, ocr_pags, n = _texto(p, quiere)
                h = huella(texto, voc)
                dato = {"ruta": rel.as_posix(), "paginas": n, "ocr": ocr_pags, **h}
            except Exception as e:   # noqa: BLE001 — un archivo dañado no detiene el lote
                dato = {"ruta": rel.as_posix(), "error": f"{type(e).__name__}: {e}"[:150]}
            fh.write(json.dumps(dato, ensure_ascii=False) + "\n"); fh.flush()
            if k % 25 == 0:
                print(f"{k}/{len(pendientes)}  {time.time() - t0:.0f}s", flush=True)
    print("listo", flush=True)


def medir(referencia, base_json, salida):
    lista = json.load(open(base_json, encoding="utf-8"))["asegurados"]
    base = preparar_base(lista)
    salida = Path(salida)
    datos = [json.loads(l) for l in (salida / "cache.jsonl").open(encoding="utf-8")]
    # Carpeta de Lau -> asegurado de la base (por el nombre de la carpeta, con las mismas reglas)
    # Registros duplicados de una misma persona en la base: se miden como uno solo (el de nombre más largo)
    limpio = lambda x: all(w not in NO_NOMBRE and not any(c.isdigit() for c in w) for w in fichas(x))
    nombres = sorted({a["cliente"] for a in base}, key=lambda x: (not limpio(x), -len(fichas(x))))   # primero nombres limpios y completos
    GRUPOS_PERSONA.clear()
    for n in nombres:
        posibles = {r for r in set(GRUPOS_PERSONA.values()) if misma_persona(n, r)}
        GRUPOS_PERSONA[n] = posibles.pop() if len(posibles) == 1 else n   # solo si es inequívoco («MIGUEL ANGEL» con dos posibles no se junta)
    carpetas = sorted({d["ruta"].split("/")[0] for d in datos})
    mapa = {}
    exactos = {}
    for a in base:
        for n in [a["nombre"], a.get("cliente")] + list(a.get("alias") or []):
            exactos.setdefault(normaliza(n), a["cliente"])
    for c in carpetas:
        if normaliza(c) in exactos:   # la carpeta se llama exactamente como un asegurado de la base
            mapa[c] = exactos[normaliza(c)]
            continue
        m = coincidencias(c, base)
        m = [x for i, x in enumerate(m) if i == 0 or rep(x["cliente"]) != rep(m[0]["cliente"])]
        mapa[c] = m[0]["cliente"] if m and m[0]["score"] >= 78 and (len(m) == 1 or m[1]["score"] <= m[0]["score"] - 15) else None
    filas, conteo, por_aseg = [], Counter(), defaultdict(Counter)
    # Dependientes aprendidos de las carpetas de Lau, en dos mitades: se aprende con una y se mide con la otra
    bases, desvios = {}, {}
    if APRENDER:
        for k in (0, 1):
            entreno = [d for i, d in enumerate(datos) if i % 2 != k]
            bases[k] = preparar_base(con_dependientes(lista, aprender_dependientes(entreno, base, mapa)))
            desvios[k] = aprender_desvios(entreno, bases[k], mapa)
    for i, d in enumerate(datos):
        carpeta = d["ruta"].split("/")[0]
        verdad = mapa.get(carpeta)
        base_i = bases.get(i % 2, base)
        if "error" in d:
            res, cli, conf = "error de lectura", None, ""
        else:
            loc = coincidencias(texto_de_huella(d), base_i)
            cli, conf = decidir(loc)
            if cli in desvios.get(i % 2, {}):   # Lau archiva a esta persona en la carpeta de otra (esposa, titular)
                cli = desvios[i % 2][cli]
            if verdad is None:
                res = "carpeta sin asegurado en la base"
            elif conf == "Alta":
                res = "automático correcto" if rep(cli) == rep(verdad) else "AUTOMÁTICO INCORRECTO"
            elif cli and rep(cli) == rep(verdad):
                res = "pregunta, sugiere el correcto"
            elif cli:
                res = "pregunta, sugiere a otro"
            else:
                res = "pregunta, sin candidato"
        conteo[res] += 1
        por_aseg[carpeta][res] += 1
        afect_lau, afect_cls = "", ""
        if verdad and len(d["ruta"].split("/")) >= 3 and any(x.get("_afectados") for x in base_i if x["cliente"] == verdad):
            afect_lau = normaliza(re.sub(r"^\d{4,8}\s+", "", d["ruta"].split("/")[1]))
            top = next((c for c in coincidencias(texto_de_huella(d), base_i) if c["cliente"] == cli), None) if "error" not in d else None
            afect_cls = (top or {}).get("afectado") or ""
            ok = afect_cls and set(fichas(afect_cls)) <= set(afect_lau.split())   # la carpeta de Lau puede traer más texto
            conteo["afectado " + ("correcto" if ok else "sin decidir" if not afect_cls else "distinto")] += 1
        filas.append({"archivo": d["ruta"], "carpeta_lau": carpeta, "afectado_lau": afect_lau, "afectado_clasificador": afect_cls, "asegurado_lau": verdad or "", "clasificador": cli or "",
                      "confianza": conf, "resultado": res, "tipo": d.get("tipo", ""), "ocr_paginas": d.get("ocr", ""), "letras": d.get("letras", "")})
    with (salida / "detalle.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(filas[0])); w.writeheader(); w.writerows(filas)
    fusiones = defaultdict(list)
    for c, v in mapa.items():
        if v:
            fusiones[rep(v)].append(c)
    duplicados = defaultdict(list)
    for n, r in GRUPOS_PERSONA.items():
        if n != r:
            duplicados[r].append(n)
    reporte = {"archivos": len(datos), "resultados": dict(conteo.most_common()),
               "carpetas_sin_asegurado": [c for c, v in mapa.items() if not v],
               "carpetas_que_se_juntan": {k: v for k, v in fusiones.items() if len(v) > 1},
               "duplicados_en_la_base": dict(duplicados),
               "por_carpeta": {c: dict(v) for c, v in sorted(por_aseg.items())}}
    (salida / "reporte.json").write_text(json.dumps(reporte, ensure_ascii=False, indent=1), encoding="utf-8")
    return reporte



def aprender_dependientes(datos, base, mapa, minimo=2):
    """Lo que Lau ya decidió: en la carpeta de cada titular, los nombres (de 2+ palabras) que comparten un apellido con él y
    aparecen en `minimo` o más documentos son, casi seguro, sus dependientes (hijos, cónyuge). Devuelve {cliente: [nombres]}."""
    por_cliente = {a["cliente"]: a for a in base}
    vistos = defaultdict(Counter)
    for d in datos:
        if "error" in d:
            continue
        titular = mapa.get(d["ruta"].split("/")[0])
        a = por_cliente.get(titular)
        if not a:
            continue
        apellidos = set(a["_tokens"])
        propios = {normaliza(v) for v in a["_nombres"]} | {normaliza(x) for x in a.get("no_relacionados") or []}   # Lau dijo que no son dependientes
        for corrida in set(d.get("corridas", [])):
            w = [x for x in corrida.split() if x not in PARTICULAS]
            if 2 <= len(w) <= 5 and corrida not in propios and set(w) & apellidos and not set(w) <= apellidos \
                    and nombre_de_persona(corrida) and normaliza(corrida) not in AGENTES:
                vistos[titular][corrida] += 1
    salida = {}
    for t, c in vistos.items():
        nombres = [n for n, k in c.most_common() if k >= minimo]
        # Fuera los pedazos: un nombre cuyas palabras ya están dentro de otro más completo
        nombres = [n for n in nombres if not any(n != m and set(fichas(n)) < set(fichas(m)) for m in nombres)]
        # Fuera quien ya es otro asegurado de la base (no es dependiente de este titular)
        salida[t] = [n for n in nombres if not any(c["cliente"] != t and c["score"] >= 92 for c in coincidencias(n, base)[:2])]
    return salida


def _parecidas(a, b):
    from difflib import SequenceMatcher
    return a == b or (min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b).ratio() >= 0.8)   # EJEMPLOS ~ EJEMPLO (error de escritura)


def aprender_desvios(datos, base, mapa, minimo=3, proporcion=0.8):
    """Lo que Lau ya decidió: si los documentos que el contenido asigna a Y terminan casi siempre (80 %+, 3 o más) en la carpeta
    de X, e Y no tiene carpeta propia, entonces Y se archiva en X (p. ej. el esposo titular cuyo RFC sale en los documentos de ella)."""
    con_carpeta = {rep(v) for v in mapa.values() if v}
    destino = defaultdict(Counter)
    for d in datos:
        if "error" in d:
            continue
        verdad = mapa.get(d["ruta"].split("/")[0])
        cli, conf = decidir(coincidencias(texto_de_huella(d), base))
        if verdad and cli and conf == "Alta" and rep(cli) != rep(verdad):
            destino[cli][verdad] += 1
        elif verdad and cli and conf == "Alta":
            destino[cli][cli] += 1
    salida = {}
    for y, c in destino.items():
        x, n = c.most_common(1)[0]
        if rep(y) not in con_carpeta and x != y and n >= minimo and n / sum(c.values()) >= proporcion:
            salida[y] = x
    return salida


def es_alias(nombre, titular):
    """Otra forma del nombre del titular: comparte 2 o más palabras con él, tolerando errores de escritura
    (la carpeta «ROSA EJEMPLOS» y los documentos «ROSA EJEMPLO GARZA»)."""
    tn, tt = fichas(nombre), fichas(titular)
    return sum(any(_parecidas(w, x) for x in tn) for w in tt) >= 2


def con_dependientes(lista, aprendidos):
    salida = []
    for a in lista:
        extra = aprendidos.get(a["cliente"], [])
        previos = [p if isinstance(p, str) else p.get("nombre", "") for p in a.get("personas") or []]
        alias = [n for n in extra if es_alias(n, a["nombre"])]
        dep = [n for n in extra if n not in alias and normaliza(n) not in {normaliza(p) for p in previos}]
        salida.append({**a, "alias": (a.get("alias") or []) + alias, "personas": previos + dep})
    return salida


if __name__ == "__main__":
    accion, ref, base_json, salida = sys.argv[1:5]
    if accion == "extraer":
        extraer(ref, base_json, salida)
    else:
        r = medir(ref, base_json, salida)
        print(json.dumps({k: r[k] for k in ("archivos", "resultados")}, ensure_ascii=False, indent=1))


def depurar_cache(cache, base_json):
    """Vuelve a filtrar las corridas guardadas con el vocabulario actual (sin releer documentos)."""
    base = preparar_base(json.load(open(base_json, encoding="utf-8"))["asegurados"])
    voc = vocabulario(base)
    lineas = []
    for l in Path(cache).open(encoding="utf-8"):
        d = json.loads(l)
        if "corridas" in d:
            nuevas = set()
            for c in d["corridas"]:
                nuevas.update(huella(c, voc)["corridas"])
            d["corridas"] = sorted(nuevas)
        lineas.append(json.dumps(d, ensure_ascii=False))
    Path(cache).write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return len(lineas)
