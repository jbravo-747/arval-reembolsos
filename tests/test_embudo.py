import json
import zipfile
from datetime import date

import pytest

from reembolsos.destino import MARCA, DestinoIncorrecto
from reembolsos.embudo import colocar_paquete


def _paquete(tmp_path, archivos):
    ruta = tmp_path / "ARVAL_EMBUDO_20261030-101500.zip"
    with zipfile.ZipFile(ruta, "w") as zf:
        manifiesto = {"formato": "arval-embudo", "version": 1, "lote": "20261030-101500", "archivos": []}
        for i, a in enumerate(archivos, 1):
            interno = f"archivos/{i:03d}_{a['nombre']}"
            zf.writestr(interno, b"contenido sintetico %d" % i)
            manifiesto["archivos"].append({"id": f"h{i}", "archivo": interno, "fecha_recepcion": "2026-10-30", **a})
        zf.writestr("manifiesto.json", json.dumps(manifiesto))
    return ruta


def test_coloca_en_evento_abierto_y_por_identificar(tmp_path):
    arval = tmp_path / "Arval"
    evento = arval / "ARVAL CLIENTES" / "JUAN PEREZ LOPEZ" / "2026-10_Reembolso 20261025"
    evento.mkdir(parents=True)
    (arval / MARCA).mkdir()
    (evento / "20261025_FACTURA_01.pdf").write_bytes(b"x")
    zip_ruta = _paquete(tmp_path, [
        {"nombre": "factura.pdf", "cliente": "Juan Pérez López", "cartera": "ARVAL CLIENTES", "tipo": "Factura PDF", "fecha_doc": "2026-10-25"},
        {"nombre": "receta.jpg", "cliente": "JUAN PEREZ LOPEZ", "cartera": "ARVAL CLIENTES", "tipo": "Receta", "fecha_doc": ""},
        {"nombre": "foto.jpg", "cliente": None, "tipo": "Otro"},
    ])
    r = colocar_paquete(zip_ruta, arval, hoy=date(2026, 10, 30))
    assert [x["resultado"] for x in r] == ["colocado"] * 3
    assert r[0]["destino"] == "ARVAL CLIENTES/JUAN PEREZ LOPEZ/2026-10_Reembolso 20261025/20261025_FACTURA_02.pdf"
    assert r[1]["destino"] == "ARVAL CLIENTES/JUAN PEREZ LOPEZ/2026-10_Reembolso 20261025/20261030_RECETA_01.jpg"
    assert r[2]["destino"] == "_Por identificar/foto.jpg"
    assert (evento / "20261025_FACTURA_01.pdf").read_bytes() == b"x"   # no pisa lo que ya estaba
    assert len((arval / "_Embudo" / "registro.jsonl").read_text(encoding="utf-8").splitlines()) == 3


def test_cliente_nuevo_abre_evento_y_no_sobrescribe(tmp_path):
    arval = tmp_path / "Arval"
    (arval / MARCA).mkdir(parents=True)
    datos = {"nombre": "a.pdf", "cliente": "ANA RUIZ", "cartera": "SAYER CLIENTES", "tipo": "Receta", "fecha_doc": "2026-10-29"}
    colocar_paquete(_paquete(tmp_path, [datos]), arval)
    otro = _paquete(tmp_path, [datos])   # mismo nombre y fecha, contenido distinto: se numera, nunca sobrescribe
    with zipfile.ZipFile(otro, "a") as zf:
        zf.writestr("archivos/001_a.pdf", b"otra receta distinta")
    r = colocar_paquete(otro, arval, hoy=date(2026, 10, 30))
    assert r[0]["destino"] == "SAYER CLIENTES/ANA RUIZ/2026-10_Expediente 20261030/20261029_RECETA_02.pdf"


def test_no_escribe_en_una_carpeta_sin_marca(tmp_path):
    arval = tmp_path / "Arval"
    arval.mkdir()
    zip_ruta = _paquete(tmp_path, [{"nombre": "a.pdf", "cliente": None, "tipo": "Otro"}])
    with pytest.raises(DestinoIncorrecto):
        colocar_paquete(zip_ruta, arval)
    assert list(arval.iterdir()) == []


def test_documento_de_poliza_de_grupo_va_a_su_carpeta_y_no_cuenta_como_asegurado(tmp_path):
    arval = tmp_path / "Arval"
    (arval / MARCA).mkdir(parents=True)
    r = colocar_paquete(_paquete(tmp_path, [
        {"nombre": "endoso.pdf", "cliente": None, "nivel": "grupo", "grupo": "SAYER CLIENTES", "cartera": "SAYER CLIENTES",
         "tipo": "Operación de seguro (no reembolso)", "fecha_doc": "2026-11-01"},
        {"nombre": "receta.pdf", "cliente": "ANA RUIZ", "nivel": "asegurado", "cartera": "SAYER CLIENTES", "tipo": "Receta", "fecha_doc": "2026-11-02"},
    ]), arval, hoy=date(2026, 11, 12))
    assert r[0]["destino"] == "SAYER CLIENTES/_Póliza de grupo/20261101_SEGURO_01.pdf"
    assert r[1]["destino"] == "SAYER CLIENTES/ANA RUIZ/2026-10_Expediente 20261030/20261102_RECETA_01.pdf"
    from reembolsos.puente import catalogo_destino, expedientes_destino
    assert [c.nombre for c in catalogo_destino(arval).clientes] == ["ANA RUIZ"]
    assert [e["cliente"] for e in expedientes_destino(arval, hoy=date(2026, 11, 12))] == ["ANA RUIZ"]


def test_arma_la_relacion_de_gastos_del_asegurado(tmp_path):
    from reembolsos import relacion_gastos as rg
    arval = tmp_path / "Arval"
    (arval / MARCA).mkdir(parents=True)
    zip_ruta = _paquete(tmp_path, [
        {"nombre": "factura.pdf", "cliente": "ROSA EJEMPLO GARZA", "cartera": "SAYER CLIENTES", "tipo": "Factura PDF", "fecha_doc": "2026-10-02",
         "relacion": {"tipo": "factura", "factura": "B 55", "fecha": "2026-10-02", "monto": 950.0, "concepto": "FACTURA LABORATORIO EJEMPLO"}},
        {"nombre": "finiquito.pdf", "cliente": "ROSA EJEMPLO GARZA", "cartera": "SAYER CLIENTES", "tipo": "Finiquito o dictamen",
         "relacion": {"tipo": "finiquito", "folio": "SIGEJ1", "fecha": "2026-10-25", "reclamacion": "2026XX9", "estatus": "PAGADA",
                      "facturas": [{"factura": "B55", "pagado": 900}]}},
        {"nombre": "receta.jpg", "cliente": "ROSA EJEMPLO GARZA", "cartera": "SAYER CLIENTES", "tipo": "Receta"},
    ])
    r = colocar_paquete(zip_ruta, arval, hoy=date(2026, 10, 30))
    assert all(x["resultado"] == "colocado" for x in r)
    ruta = arval / "SAYER CLIENTES" / "ROSA EJEMPLO GARZA" / rg.NOMBRE_ARCHIVO
    _, filas, nuestra = rg.leer(ruta)
    assert nuestra and len(filas) == 1
    f = filas[0]
    assert f["MONTO"] == 950 and f["MONTO PAGADO"] == 900 and f["FOLIO"] == "SIGEJ1" and f["ESTATUS"] == "PAGADA"
    registro = (arval / "_Embudo" / "registro.jsonl").read_text(encoding="utf-8")
    assert '"relacion": "SAYER CLIENTES/ROSA EJEMPLO GARZA"' in registro


def test_volver_a_guardar_lo_mismo_no_duplica(tmp_path):
    arval = tmp_path / "Arval"
    (arval / MARCA).mkdir(parents=True)
    docs = [{"nombre": "estudio.pdf", "cliente": "ROSA EJEMPLO GARZA", "cartera": "SAYER CLIENTES", "tipo": "Estudio o resultado", "fecha_doc": "2026-10-02"},
            {"nombre": "foto.jpg", "cliente": None, "tipo": "Otro"}]
    primero = colocar_paquete(_paquete(tmp_path, docs), arval, hoy=date(2026, 10, 30))
    segundo = colocar_paquete(_paquete(tmp_path, docs), arval, hoy=date(2026, 10, 31))
    assert [x["destino"] for x in segundo] == [x["destino"] for x in primero]
    assert all(x.get("duplicado") and x["resultado"] == "colocado" for x in segundo)
    assert len([p for p in arval.rglob("*") if p.is_file() and "_Embudo" not in p.parts and MARCA not in p.parts]) == 2


def test_empresa_afectado_y_siniestro(tmp_path):
    arval = tmp_path / "Arval"
    (arval / MARCA).mkdir(parents=True)
    # Carpeta que Lau ya tenía: la del alumno con la fecha del siniestro delante
    (arval / "ARVAL CLIENTES" / "ESCUELA EJEMPLO" / "010124 LUIS PRUEBA SOTO").mkdir(parents=True)
    docs = [
        {"nombre": "receta.pdf", "cliente": "ESCUELA EJEMPLO", "cartera": "ARVAL CLIENTES", "afectado": "LUIS PRUEBA SOTO", "tipo": "Receta", "fecha_doc": "2026-10-20"},
        {"nombre": "carta.pdf", "cliente": "ESCUELA EJEMPLO", "cartera": "ARVAL CLIENTES", "afectado": "LUIS PRUEBA SOTO", "tipo": "Otro", "fecha_doc": "2026-10-22",
         "siniestro": "2026 HI-0001"},
        {"nombre": "poliza.pdf", "cliente": None, "nivel": "grupo", "empresa": "ESCUELA EJEMPLO", "cartera": "ARVAL CLIENTES", "tipo": "Operación de seguro (no reembolso)"},
        {"nombre": "finiquito.pdf", "cliente": "ESCUELA EJEMPLO", "cartera": "ARVAL CLIENTES", "afectado": "ANA NUEVA RUIZ", "tipo": "Finiquito o dictamen",
         "siniestro": "2026HI0002"},
    ]
    r = colocar_paquete(_paquete(tmp_path, docs), arval, hoy=date(2026, 10, 30))
    d = {x["nombre"]: x["destino"] for x in r}
    # el evento abierto de la receta toma el número del siniestro cuando llega la carta (se renombra, no se duplica)
    assert d["receta.pdf"].split("/")[:3] == ["ARVAL CLIENTES", "ESCUELA EJEMPLO", "010124 LUIS PRUEBA SOTO"]
    assert d["carta.pdf"].startswith("ARVAL CLIENTES/ESCUELA EJEMPLO/010124 LUIS PRUEBA SOTO/2026-10_Siniestro 2026 HI-0001/")
    assert (arval / d["carta.pdf"]).exists()
    receta = list((arval / "ARVAL CLIENTES" / "ESCUELA EJEMPLO" / "010124 LUIS PRUEBA SOTO").rglob("*RECETA*"))
    assert len(receta) == 1 and "Siniestro" in receta[0].parent.name
    assert d["poliza.pdf"].startswith("ARVAL CLIENTES/ESCUELA EJEMPLO/_Póliza de grupo/")
    assert d["finiquito.pdf"].startswith("ARVAL CLIENTES/ESCUELA EJEMPLO/ANA NUEVA RUIZ/2026-10_Siniestro 2026HI0002/")
    # un segundo documento del mismo siniestro (escrito distinto) cae en la misma carpeta
    r2 = colocar_paquete(_paquete(tmp_path, [{"nombre": "factura.pdf", "cliente": "ESCUELA EJEMPLO", "cartera": "ARVAL CLIENTES",
                                              "afectado": "LUIS PRUEBA SOTO", "tipo": "Factura PDF", "siniestro": "2026HI0001", "fecha_doc": "2026-12-01"}]),
                         arval, hoy=date(2026, 12, 5))
    assert "/2026-10_Siniestro 2026 HI-0001/" in r2[0]["destino"]
