#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Importa el personal desde el Excel BASE_DE_DATOS_ACTIVOS_Y_PASIVOS a Odoo (XML-RPC).

Se ejecuta en la PC del usuario: los datos personales no salen de ahí.
Solo usa la librería estándar y openpyxl.

Por defecto es una SIMULACIÓN (dry-run): no escribe nada en Odoo. Con --apply sí.
Es idempotente: el empleado se identifica por cédula; si ya existe solo se
completan los campos vacíos y se ajusta activo/archivado.

Mapeo:
    Departamento -> hr.department      Cargo -> hr.job
    Centro de Costo -> operaciones.puesto
    Área -> etiquetas del empleado      Teléfono -> mobile_phone
    Dirección -> private_street         Motivo de retiro -> motivo de salida
    Estado ACTIVO/CESANTE -> activo/archivado (o por nombre de hoja)
    Una persona = un empleado; cada fila = un contrato (reingresos incluidos).

Ejemplo:
    python importar_personal.py --xlsx datos.xlsx --url http://localhost:8069 \\
        --db odoo_dev --user admin            # simulación
    ODOO_PASSWORD=... python importar_personal.py ... --apply
"""
import argparse
import csv
import getpass
import os
import re
import sys
import unicodedata
import xmlrpc.client
from collections import Counter
from datetime import date, datetime, timedelta

# ----------------------------------------------------------------------
# Utilidades puras (se prueban sin Odoo)
# ----------------------------------------------------------------------

ALIAS = {
    'cedula': ['id', 'cedula', 'cedula de identidad', 'identificacion', 'ci', 'cedula/pasaporte'],
    'nombre': ['apellidos y nombres', 'nombres y apellidos', 'nombre', 'nombres',
               'empleado', 'agente', 'colaborador', 'nombre completo'],
    'apellidos': ['apellidos', 'apellido'],
    'departamento': ['departamento'],
    'cargo': ['cargo'],
    'puesto': ['centro de costo', 'centro de costos', 'puesto'],
    'area': ['area'],
    'subarea': ['subarea', 'sub area'],
    'telefono': ['telefono', 'celular', 'telefono celular', 'movil'],
    'direccion': ['direccion', 'domicilio'],
    'motivo': ['motivo de retiro', 'motivo retiro', 'motivo de salida', 'motivo'],
    'estado': ['estado', 'situacion'],
    'ingreso': ['inicio de contrato', 'fecha de ingreso', 'fecha ingreso', 'ingreso', 'fecha de entrada'],
    'salida': ['fecha fin de contrato', 'fecha de salida', 'fecha salida', 'fecha de retiro', 'fecha retiro', 'salida'],
}


def normalizar(texto):
    """Minúsculas, sin tildes ni signos: 'Teléfono  ' -> 'telefono'."""
    texto = unicodedata.normalize('NFKD', str(texto or ''))
    texto = ''.join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r'[^a-z0-9/]+', ' ', texto.lower()).strip()


def limpiar(valor):
    if valor is None:
        return ''
    return re.sub(r'\s+', ' ', str(valor)).strip()


def cedula_valida(cedula):
    """Valida la cédula ecuatoriana (10 dígitos, provincia, módulo 10)."""
    if not re.fullmatch(r'\d{10}', cedula or ''):
        return False
    provincia = int(cedula[:2])
    if not (1 <= provincia <= 24 or provincia in (30,)):
        return False
    if int(cedula[2]) > 5:
        return False
    total = 0
    for i, c in enumerate(cedula[:9]):
        n = int(c) * (2 if i % 2 == 0 else 1)
        total += n - 9 if n > 9 else n
    return (10 - total % 10) % 10 == int(cedula[9])


def enmascarar(cedula):
    cedula = cedula or ''
    return cedula[:2] + '*' * max(len(cedula) - 4, 0) + cedula[-2:] if len(cedula) > 4 else '***'


def parsear_fecha(valor):
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    texto = limpiar(valor)
    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%y'):
        try:
            return datetime.strptime(texto, fmt).date()
        except ValueError:
            pass
    return None


def mapear_columnas(cabecera):
    """Devuelve ({campo: indice}, [encabezados sin mapear])."""
    normal = [normalizar(c) for c in cabecera]
    mapa = {}
    for campo, alias in ALIAS.items():
        for a in alias:
            if a in normal:
                mapa[campo] = normal.index(a)
                break
    usados = set(mapa.values())
    sin_mapear = [limpiar(c) for i, c in enumerate(cabecera) if limpiar(c) and i not in usados]
    return mapa, sin_mapear


def es_cesante(texto):
    return 'cesant' in normalizar(texto) or 'inactiv' in normalizar(texto)


# ----------------------------------------------------------------------
# Lectura del Excel
# ----------------------------------------------------------------------

def leer_excel(ruta, fila_cabecera=5, hoja=None):
    """Genera dicts por fila. Incluye el número de fila y la hoja."""
    from openpyxl import load_workbook
    libro = load_workbook(ruta, read_only=True, data_only=True)
    hojas = [libro[hoja]] if hoja else libro.worksheets
    filas_out, sin_mapear_total = [], set()
    for ws in hojas:
        filas = list(ws.iter_rows(values_only=True))
        idx = fila_cabecera - 1
        mapa, sin_mapear = {}, []
        if idx < len(filas):
            mapa, sin_mapear = mapear_columnas(filas[idx])
        if 'cedula' not in mapa:  # la cabecera no está donde se esperaba: se busca
            for i, fila in enumerate(filas[:20]):
                m, s = mapear_columnas(fila)
                if 'cedula' in m:
                    idx, mapa, sin_mapear = i, m, s
                    break
        if 'cedula' not in mapa:
            continue
        sin_mapear_total.update(sin_mapear)
        for n, fila in enumerate(filas[idx + 1:], start=idx + 2):
            if not any(c not in (None, '') for c in fila):
                continue
            registro = {'_fila': n, '_hoja': ws.title}
            for campo, col in mapa.items():
                registro[campo] = fila[col] if col < len(fila) else None
            filas_out.append(registro)
    return filas_out, sorted(sin_mapear_total)


# ----------------------------------------------------------------------
# Clientes de Odoo (el de verdad y la interfaz mínima que usa la lógica)
# ----------------------------------------------------------------------

class ClienteOdoo:
    """XML-RPC. Interfaz: buscar / crear / escribir."""

    def __init__(self, url, db, usuario, clave):
        self.db, self.clave = db, clave
        self.common = xmlrpc.client.ServerProxy(url.rstrip('/') + '/xmlrpc/2/common')
        self.models = xmlrpc.client.ServerProxy(url.rstrip('/') + '/xmlrpc/2/object')
        self.uid = self.common.authenticate(db, usuario, clave, {})
        if not self.uid:
            raise SystemExit('Autenticación fallida: revise base de datos, usuario y clave.')

    def _call(self, modelo, metodo, *args, **kw):
        return self.models.execute_kw(self.db, self.uid, self.clave, modelo, metodo, list(args), kw)

    def buscar(self, modelo, dominio, campos, inactivos=False):
        ctx = {'active_test': False} if inactivos else {}
        filas = self._call(modelo, 'search_read', dominio, fields=campos, context=ctx)
        for f in filas:  # many2one -> id; many2many ya viene como lista de ids
            for k, v in f.items():
                if isinstance(v, list) and len(v) == 2 and isinstance(v[1], str):
                    f[k] = v[0]
        return filas

    def crear(self, modelo, vals):
        return self._call(modelo, 'create', vals)

    def escribir(self, modelo, ids, vals):
        return self._call(modelo, 'write', ids, vals)


def _detalle_error(fault):
    lineas = [l.strip() for l in (fault.faultString or '').splitlines() if l.strip()]
    return ' | '.join(lineas[-3:])[:300]


# ----------------------------------------------------------------------
# Lógica de importación
# ----------------------------------------------------------------------

CATALOGOS = {
    'departamento': ('hr.department', 'department_id'),
    'cargo': ('hr.job', 'job_id'),
    'puesto': ('operaciones.puesto', 'puesto_id'),
}


class Importador:
    def __init__(self, cliente, aplicar=False, permitir_cedula_invalida=False, lote=50):
        self.c, self.aplicar = cliente, aplicar
        self.permitir_invalida = permitir_cedula_invalida
        self.lote = lote
        self.cache = {}
        self.stats = Counter()
        self.anomalias = []  # (fila, hoja, cedula_enmascarada, tipo, detalle)
        self._falsos = -1    # ids provisionales en simulación

    # -- catálogos --
    def _catalogo(self, modelo, nombre, campo_nombre='name'):
        clave = (modelo, nombre.casefold())
        if clave in self.cache:
            return self.cache[clave]
        hallado = self.c.buscar(modelo, [(campo_nombre, '=ilike', re.sub(r'([\\%_])', r'\\\1', nombre))], ['id'], inactivos=True)
        if hallado:
            id_ = hallado[0]['id']
        else:
            self.stats['catalogo_nuevo:' + modelo] += 1
            if self.aplicar:
                id_ = self.c.crear(modelo, {campo_nombre: nombre})
            else:
                id_, self._falsos = self._falsos, self._falsos - 1
        self.cache[clave] = id_
        return id_

    def _anomalia(self, reg, tipo, detalle=''):
        self.anomalias.append((reg['_fila'], reg['_hoja'], enmascarar(limpiar(reg.get('cedula'))),
                               tipo, detalle))
        self.stats['anomalia:' + tipo] += 1

    # -- valores de una fila --
    def _valores(self, reg, cedula, nombre, cesante):
        vals = {'name': nombre, 'identification_id': cedula, 'active': not cesante}
        for campo, (modelo, campo_odoo) in CATALOGOS.items():
            if limpiar(reg.get(campo)):
                vals[campo_odoo] = self._catalogo(modelo, limpiar(reg[campo]))
        if limpiar(reg.get('area')):
            vals['category_ids'] = [self._catalogo('hr.employee.category', limpiar(reg['area']))]
        if limpiar(reg.get('subarea')):
            vals['subarea'] = limpiar(reg['subarea'])
        if limpiar(reg.get('telefono')):
            vals['mobile_phone'] = limpiar(reg['telefono'])
        if limpiar(reg.get('direccion')):
            vals['private_street'] = limpiar(reg['direccion'])
        if cesante and limpiar(reg.get('motivo')):
            vals['departure_reason_id'] = self._catalogo('hr.departure.reason', limpiar(reg['motivo']))
            vals['departure_description'] = limpiar(reg['motivo'])
        elif cesante:
            self._anomalia(reg, 'cesante_sin_motivo')
        return vals

    def _fila_cesante(self, reg):
        if limpiar(reg.get('estado')):
            return es_cesante(reg.get('estado'))
        return es_cesante(reg['_hoja'])

    def _validar(self, reg):
        """Devuelve (cedula, nombre) o None si la fila no se puede importar."""
        bruto = limpiar(reg.get('cedula'))
        cedula = re.sub(r'\D', '', bruto).zfill(10) if bruto else ''
        nombre = limpiar(reg.get('nombre'))
        if reg.get('apellidos'):
            nombre = (limpiar(reg['apellidos']) + ' ' + nombre).strip()
        motivo = None
        if not cedula:
            motivo = 'sin_cedula'
        elif not nombre:
            motivo = 'sin_nombre'
        elif not cedula_valida(cedula):
            self._anomalia(reg, 'cedula_invalida', 'dígito verificador o formato')
            if not self.permitir_invalida:
                motivo = 'ya_informada'
        if motivo:
            if motivo != 'ya_informada':
                self._anomalia(reg, motivo)
            self.stats['filas_omitidas'] += 1
            return None
        return cedula, nombre

    # -- una persona: puede tener varias filas (reingresos, contratos sucesivos) --
    def procesar_persona(self, cedula, nombre, regs):
        activos = [r for r in regs if not self._fila_cesante(r)]
        cesante = not activos
        # La ficha del empleado sale de su fila vigente (o de la más reciente).
        clave = ((lambda r: parsear_fecha(r.get('ingreso')) or date.min) if activos else
                 (lambda r: parsear_fecha(r.get('salida')) or parsear_fecha(r.get('ingreso')) or date.min))
        principal = max(activos or regs, key=clave)
        vals = self._valores(principal, cedula, nombre, cesante)
        if len(regs) > 1:
            self.stats['personas_con_varias_filas'] += 1

        existentes = self.c.buscar(
            'hr.employee', [('identification_id', '=', cedula)], list(vals) + ['id'], inactivos=True)
        if len(existentes) > 1:
            self._anomalia(principal, 'cedula_duplicada_en_odoo', '%d empleados' % len(existentes))
            self.stats['filas_omitidas'] += len(regs)
            return
        if existentes:
            emp_id = existentes[0]['id']
            cambios = self._solo_vacios(existentes[0], vals)
            if cambios:
                self.stats['actualizados'] += 1
                if self.aplicar:
                    self.c.escribir('hr.employee', [emp_id], cambios)
            else:
                self.stats['sin_cambios'] += 1
        else:
            self.stats['nuevos'] += 1
            emp_id = self._falsos
            self._falsos -= 1
            if self.aplicar:
                emp_id = self.c.crear('hr.employee', vals)
        self.stats['personas_cesantes' if cesante else 'personas_activas'] += 1

        inicios = set()
        if existentes:
            inicios = {c.get('date_start') for c in self.c.buscar(
                'hr.contract', [('employee_id', '=', emp_id)], ['date_start'], inactivos=True)}
        # Cronológico: cada contrato termina antes de que empiece el siguiente
        # (Odoo no admite contratos de una misma persona que se solapen ni un día).
        regs_ord = sorted(regs, key=lambda r: parsear_fecha(r.get('ingreso')) or date.min)
        inicios_ord = [parsear_fecha(r.get('ingreso')) for r in regs_ord]
        for k, reg in enumerate(regs_ord):
            limite = next((d for d in inicios_ord[k + 1:] if d and d != inicios_ord[k]), None)
            self._contrato(reg, emp_id, nombre, inicios, limite)

    @staticmethod
    def _solo_vacios(actual, vals):
        """Campos que faltan en Odoo (no se pisa lo ya cargado); 'active' sí se sincroniza."""
        cambios = {}
        for k, v in vals.items():
            if k == 'identification_id':
                continue
            if k == 'active':
                if actual.get('active') != v:
                    cambios[k] = v
            elif k == 'category_ids':
                faltan = [i for i in v if i not in (actual.get(k) or [])]
                if faltan:
                    cambios[k] = [(4, i) for i in faltan]
            elif not actual.get(k):
                cambios[k] = v
        return cambios

    def _contrato(self, reg, emp_id, nombre, inicios, limite=None):
        ingreso = parsear_fecha(reg.get('ingreso'))
        if not ingreso:
            self._anomalia(reg, 'sin_fecha_ingreso', 'no se crea contrato')
            return
        if ingreso.isoformat() in inicios:
            self.stats['contratos_existentes'] += 1
            return
        cesante = self._fila_cesante(reg)
        salida = parsear_fecha(reg.get('salida'))
        if salida and salida < ingreso:
            self._anomalia(reg, 'salida_anterior_a_ingreso')
            salida = None
        if limite and (not salida or salida >= limite):
            self._anomalia(reg, 'fin_ajustado_por_solapamiento',
                           'fin %s -> %s' % (salida or 'vacío', limite - timedelta(days=1)))
            salida = limite - timedelta(days=1)
        contrato = {
            'name': 'Contrato %s' % nombre,
            'employee_id': emp_id,
            'date_start': ingreso.isoformat(),
            'date_end': salida.isoformat() if salida else False,
            'wage': 0.0,  # el Excel no trae salario: se completa luego
            'state': 'close' if cesante else 'open',
        }
        if limpiar(reg.get('departamento')):
            contrato['department_id'] = self._catalogo('hr.department', limpiar(reg['departamento']))
        if limpiar(reg.get('cargo')):
            contrato['job_id'] = self._catalogo('hr.job', limpiar(reg['cargo']))
        if self.aplicar:
            try:
                self.c.crear('hr.contract', contrato)
            except xmlrpc.client.Fault as e:
                self._anomalia(reg, 'error_contrato', _detalle_error(e))
                self.stats['contratos_con_error'] += 1
                return
        inicios.add(ingreso.isoformat())
        self.stats['contratos_nuevos'] += 1

    def ejecutar(self, filas):
        grupos = {}
        for reg in filas:
            valido = self._validar(reg)
            if valido:
                grupos.setdefault(valido[0], (valido[1], []))[1].append(reg)
        total = len(grupos)
        for i, (cedula, (nombre, regs)) in enumerate(grupos.items(), start=1):
            try:
                self.procesar_persona(cedula, nombre, regs)
            except xmlrpc.client.Fault as e:
                # Un error de Odoo en una persona no debe abortar el lote: se informa y se sigue.
                self._anomalia(regs[0], 'error_odoo', _detalle_error(e))
                self.stats['personas_con_error'] += 1
            if self.lote and i % self.lote == 0:
                print('  ... %d/%d personas' % (i, total), file=sys.stderr)
        return self.stats

    def escribir_informe(self, ruta):
        with open(ruta, 'w', newline='', encoding='utf-8-sig') as f:
            w = csv.writer(f)
            w.writerow(['fila', 'hoja', 'cedula_enmascarada', 'anomalia', 'detalle'])
            w.writerows(self.anomalias)


def imprimir_resumen(stats, filas, sin_mapear, aplicar):
    print('\n=== %s ===' % ('APLICADO' if aplicar else 'SIMULACIÓN (nada se escribió)'))
    print('Filas leídas: %d' % len(filas))
    for k in sorted(stats):
        print('  %-40s %d' % (k, stats[k]))
    if sin_mapear:
        print('Columnas del Excel sin mapear (%d): %s' % (len(sin_mapear), ', '.join(sin_mapear)))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--xlsx', required=True)
    p.add_argument('--url', default='http://localhost:8069')
    p.add_argument('--db', required=True)
    p.add_argument('--user', required=True)
    p.add_argument('--password', default=None, help='o variable ODOO_PASSWORD; si falta se pregunta')
    p.add_argument('--apply', action='store_true', help='escribe en Odoo (por defecto simula)')
    p.add_argument('--informe', default='informe_importacion.csv')
    p.add_argument('--lote', type=int, default=50, help='cada cuántas filas informar progreso')
    p.add_argument('--hoja', default=None)
    p.add_argument('--fila-cabecera', type=int, default=5)
    p.add_argument('--permitir-cedula-invalida', action='store_true')
    a = p.parse_args(argv)

    clave = a.password or os.environ.get('ODOO_PASSWORD') or getpass.getpass('Contraseña de Odoo: ')
    filas, sin_mapear = leer_excel(a.xlsx, a.fila_cabecera, a.hoja)
    if not filas:
        raise SystemExit('No se encontraron filas: revise la hoja y la fila de cabecera.')
    imp = Importador(ClienteOdoo(a.url, a.db, a.user, clave), a.apply, a.permitir_cedula_invalida, a.lote)
    imp.ejecutar(filas)
    imp.escribir_informe(a.informe)
    imprimir_resumen(imp.stats, filas, sin_mapear, a.apply)
    print('Informe de anomalías (cédulas enmascaradas): %s' % a.informe)
    if not a.apply:
        print('Para escribir en Odoo repita el comando con --apply.')


if __name__ == '__main__':
    main()
