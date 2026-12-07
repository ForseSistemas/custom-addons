#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pruebas del importador con un cliente Odoo simulado y un Excel sintético.

Ejecutar:  python3 -m unittest forsemax_operaciones/scripts/test_importar_personal.py
(Todos los datos son ficticios.)
"""
import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import importar_personal as imp  # noqa: E402

CED_OK_1 = '1710034065'   # cédulas de ejemplo con dígito verificador correcto
CED_OK_2 = '0912345675'
CED_MAL = '1710034066'


class FakeOdoo:
    """Implementa buscar/crear/escribir sobre diccionarios en memoria."""

    def __init__(self):
        self.datos = {}
        self.sig = 1
        self.escrituras = 0

    def _tabla(self, modelo):
        return self.datos.setdefault(modelo, {})

    def buscar(self, modelo, dominio, campos, inactivos=False):
        res = []
        for id_, fila in self._tabla(modelo).items():
            if not inactivos and not fila.get('active', True):
                continue
            ok = True
            for campo, op, valor in dominio:
                v = fila.get(campo)
                if op == '=':
                    ok &= v == valor
                elif op == '=ilike':
                    ok &= str(v or '').casefold() == str(valor).casefold()
            if ok:
                res.append(dict(fila, id=id_))
        return res

    def crear(self, modelo, vals):
        id_ = self.sig
        self.sig += 1
        self.escrituras += 1
        fila = dict(vals)
        if 'category_ids' in fila:
            fila['category_ids'] = list(fila['category_ids'])
        fila.setdefault('active', True)
        self._tabla(modelo)[id_] = fila
        return id_

    def escribir(self, modelo, ids, vals):
        self.escrituras += 1
        for i in ids:
            fila = self._tabla(modelo)[i]
            for k, v in vals.items():
                if k == 'category_ids':
                    fila.setdefault(k, [])
                    fila[k] += [c[1] for c in v if c[0] == 4]
                else:
                    fila[k] = v


def hacer_excel(ruta, filas_activos, filas_cesantes=(), cab=None):
    from openpyxl import Workbook
    wb = Workbook()
    cab = cab or ['Cédula', 'Apellidos y Nombres', 'Departamento', 'Cargo', 'Centro de Costo',
           'Área', 'Teléfono', 'Dirección', 'Motivo de retiro', 'Fecha de Ingreso',
           'Fecha de Salida', 'Columna Extra']
    ws = wb.active
    ws.title = 'ACTIVOS'
    for hoja, filas in ((ws, filas_activos), (wb.create_sheet('CESANTES'), filas_cesantes)):
        hoja['A1'] = 'Título del reporte'          # filas de relleno antes de la cabecera
        hoja.append([])
        hoja.append([])
        hoja.append([])
        hoja.append(cab)                            # fila 5
        for f in filas:
            hoja.append(list(f))
    wb.save(ruta)


def fila(ced, nombre='Ana Prueba', **kw):
    d = dict(dep='Operaciones', cargo='Guardia', puesto='Puesto Norte', area='Zona 1',
             tel='0999999999', dir='Calle Falsa 123', motivo='', ing=date(2024, 1, 15),
             sal=None, extra='x')
    d.update(kw)
    return [ced, nombre, d['dep'], d['cargo'], d['puesto'], d['area'], d['tel'], d['dir'],
            d['motivo'], d['ing'], d['sal'], d['extra']]


class TestUtilidades(unittest.TestCase):
    def test_cedula_valida(self):
        self.assertTrue(imp.cedula_valida(CED_OK_1))
        self.assertTrue(imp.cedula_valida(CED_OK_2))
        self.assertFalse(imp.cedula_valida(CED_MAL))
        self.assertFalse(imp.cedula_valida('123'))
        self.assertFalse(imp.cedula_valida('9910034065'))   # provincia inexistente
        self.assertFalse(imp.cedula_valida('1790034065'))   # tercer dígito > 5

    def test_normalizar_y_mapeo(self):
        self.assertEqual(imp.normalizar('  Teléfono '), 'telefono')
        mapa, sin = imp.mapear_columnas(['Cédula', 'Centro de Costo', 'Algo raro', None])
        self.assertEqual(mapa, {'cedula': 0, 'puesto': 1})
        self.assertEqual(sin, ['Algo raro'])

    def test_enmascarar(self):
        self.assertEqual(imp.enmascarar('1710034065'), '17******65')

    def test_fechas(self):
        self.assertEqual(imp.parsear_fecha('15/01/2024'), date(2024, 1, 15))
        self.assertEqual(imp.parsear_fecha(date(2024, 1, 15)), date(2024, 1, 15))
        self.assertIsNone(imp.parsear_fecha('basura'))


class TestImportador(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.xlsx = os.path.join(self.tmp.name, 'datos.xlsx')
        hacer_excel(
            self.xlsx,
            [fila(CED_OK_1), fila(CED_OK_2, 'Beto Prueba', puesto='Puesto Sur'),
             fila(CED_MAL, 'Cédula Mala'), fila('', 'Sin Cédula')],
            [fila('1700000001', 'Carla Cesante', motivo='Renuncia voluntaria',
                  sal=date(2025, 6, 30))],
        )

    def _correr(self, odoo, aplicar):
        filas, sin_mapear = imp.leer_excel(self.xlsx)
        i = imp.Importador(odoo, aplicar=aplicar)
        i.ejecutar(filas)
        return i, filas, sin_mapear

    def test_lee_cabecera_en_fila_5_de_ambas_hojas(self):
        filas, sin_mapear = imp.leer_excel(self.xlsx)
        self.assertEqual(len(filas), 5)
        self.assertEqual({f['_hoja'] for f in filas}, {'ACTIVOS', 'CESANTES'})
        self.assertEqual(sin_mapear, ['Columna Extra'])

    def test_dry_run_no_escribe(self):
        odoo = FakeOdoo()
        i, _, _ = self._correr(odoo, aplicar=False)
        self.assertEqual(odoo.escrituras, 0)
        self.assertEqual(i.stats['nuevos'], 3)   # Ana, Beto, Carla (cédula 1700000001 es válida)
        self.assertEqual(i.stats['filas_omitidas'], 2)  # cédula mala y sin cédula

    def test_apply_crea_y_mapea(self):
        odoo = FakeOdoo()
        i, _, _ = self._correr(odoo, aplicar=True)
        emps = {e['identification_id']: e for e in odoo.datos['hr.employee'].values()}
        ana = emps[CED_OK_1]
        self.assertTrue(ana['active'])
        self.assertEqual(ana['mobile_phone'], '0999999999')
        self.assertEqual(ana['private_street'], 'Calle Falsa 123')
        for campo in ('department_id', 'job_id', 'puesto_id', 'category_ids'):
            self.assertIn(campo, ana)
        carla = emps['1700000001']
        self.assertFalse(carla['active'])                 # CESANTES -> archivado
        self.assertIn('departure_reason_id', carla)
        contratos = list(odoo.datos['hr.contract'].values())
        self.assertEqual(len(contratos), 3)               # uno por fila válida
        self.assertEqual({c['state'] for c in contratos}, {'open', 'close'})
        self.assertEqual(len(odoo.datos['operaciones.puesto']), 2)  # Norte y Sur, sin duplicar
        tipos = {a[3] for a in i.anomalias}
        self.assertEqual(tipos, {'cedula_invalida', 'sin_cedula'})

    def test_idempotente(self):
        odoo = FakeOdoo()
        self._correr(odoo, aplicar=True)
        antes = {m: len(t) for m, t in odoo.datos.items()}
        i2, _, _ = self._correr(odoo, aplicar=True)
        despues = {m: len(t) for m, t in odoo.datos.items()}
        self.assertEqual(antes, despues)
        self.assertEqual(i2.stats['nuevos'], 0)
        self.assertEqual(i2.stats['contratos_nuevos'], 0)

    def test_no_pisa_datos_existentes_y_rellena_vacios(self):
        odoo = FakeOdoo()
        odoo.crear('hr.employee', {'name': 'Nombre Manual', 'identification_id': CED_OK_1,
                                   'mobile_phone': '0111111111'})
        self._correr(odoo, aplicar=True)
        ana = next(e for e in odoo.datos['hr.employee'].values()
                   if e['identification_id'] == CED_OK_1)
        self.assertEqual(ana['mobile_phone'], '0111111111')   # no se pisó
        self.assertEqual(ana['private_street'], 'Calle Falsa 123')  # se completó

    def test_reingreso_activo_no_se_archiva_y_conserva_contratos(self):
        """La misma cédula en ACTIVOS y en CESANTES: un empleado activo, dos contratos."""
        xlsx = os.path.join(self.tmp.name, 'reingreso.xlsx')
        hacer_excel(
            xlsx,
            [fila(CED_OK_1, ing=date(2024, 1, 15))],
            [fila(CED_OK_1, motivo='Renuncia', ing=date(2020, 3, 1), sal=date(2022, 5, 31)),
             fila(CED_OK_1, motivo='Renuncia', ing=date(2022, 9, 1), sal=date(2023, 8, 31))],
        )
        for _ in range(2):  # la segunda pasada no debe duplicar nada
            odoo = self.odoo_previo = getattr(self, 'odoo_previo', FakeOdoo())
            filas, _ = imp.leer_excel(xlsx)
            i = imp.Importador(odoo, aplicar=True)
            i.ejecutar(filas)
        emps = list(odoo.datos['hr.employee'].values())
        self.assertEqual(len(emps), 1)
        self.assertTrue(emps[0]['active'])
        estados = sorted(c['state'] for c in odoo.datos['hr.contract'].values())
        self.assertEqual(estados, ['close', 'close', 'open'])
        self.assertEqual(i.stats['contratos_nuevos'], 0)
        self.assertEqual(i.stats['contratos_existentes'], 3)

    def test_contratos_que_se_solapan_un_dia_se_ajustan(self):
        xlsx = os.path.join(self.tmp.name, 'solape.xlsx')
        hacer_excel(
            xlsx,
            [fila(CED_OK_1, ing=date(2022, 12, 15))],
            [fila(CED_OK_1, motivo='Renuncia', ing=date(2021, 12, 15), sal=date(2022, 12, 15))],
        )
        odoo = FakeOdoo()
        filas, _ = imp.leer_excel(xlsx)
        i = imp.Importador(odoo, aplicar=True)
        i.ejecutar(filas)
        cerrado = next(c for c in odoo.datos['hr.contract'].values() if c['state'] == 'close')
        self.assertEqual(cerrado['date_end'], '2022-12-14')
        self.assertIn('fin_ajustado_por_solapamiento', {a[3] for a in i.anomalias})

    def test_encabezados_reales_del_excel_de_forsemax(self):
        xlsx = os.path.join(self.tmp.name, 'real.xlsx')
        cab = ['# ID', 'Empleado', 'Area', 'Departamento', 'Cargo', 'Centro de Costo',
               'Subarea', 'Inicio de Contrato', 'Telefono', 'Dirección']
        hacer_excel(xlsx, [[CED_OK_1, 'Ana Prueba', 'Zona 1', 'Operaciones', 'Guardia',
                            'Puesto Norte', 'Garita 2', date(2024, 1, 15), '0999999999', 'Calle 1']],
                    cab=cab)
        filas, sin_mapear = imp.leer_excel(xlsx)
        self.assertEqual(sin_mapear, [])
        odoo = FakeOdoo()
        imp.Importador(odoo, aplicar=True).ejecutar(filas)
        emp = next(iter(odoo.datos['hr.employee'].values()))
        self.assertEqual(emp['identification_id'], CED_OK_1)
        self.assertEqual(emp['subarea'], 'Garita 2')
        self.assertEqual(len(odoo.datos['hr.contract']), 1)

    def test_informe_csv_enmascara_cedulas(self):
        odoo = FakeOdoo()
        i, _, _ = self._correr(odoo, aplicar=False)
        ruta = os.path.join(self.tmp.name, 'informe.csv')
        i.escribir_informe(ruta)
        with open(ruta, encoding='utf-8-sig') as f:
            texto = f.read()
        self.assertNotIn(CED_MAL, texto)
        self.assertIn('cedula_invalida', texto)

    def test_cedula_invalida_con_bandera(self):
        odoo = FakeOdoo()
        filas, _ = imp.leer_excel(self.xlsx)
        i = imp.Importador(odoo, aplicar=True, permitir_cedula_invalida=True)
        i.ejecutar(filas)
        self.assertIn(CED_MAL, {e['identification_id'] for e in odoo.datos['hr.employee'].values()})


if __name__ == '__main__':
    unittest.main()
