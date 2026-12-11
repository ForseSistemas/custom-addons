#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mueve empleados, contratos, novedades, pagos y alertas a otra empresa de Odoo.

Por defecto SIMULA (solo cuenta). Con --apply escribe. No borra nada.
Ejemplo:
  python mover_a_empresa.py --db odoo_dev --user USUARIO --desde YourCompany --empresa Forsemax
  python mover_a_empresa.py --db odoo_dev --user USUARIO --desde YourCompany --empresa Forsemax --apply
"""
import argparse
import getpass
import os
import sys
import xmlrpc.client

# (modelo, dominio extra). Los contratos van después de los empleados.
MODELOS = [
    ('hr.employee', [('active', 'in', [True, False])]),
    ('hr.contract', [('active', 'in', [True, False])]),
    ('operaciones.novedad', []),
    ('operaciones.pago', []),
]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--url', default='http://localhost:8069')
    p.add_argument('--db', required=True)
    p.add_argument('--user', required=True)
    p.add_argument('--password', default=None)
    p.add_argument('--empresa', required=True, help='nombre exacto de la empresa destino')
    p.add_argument('--desde', required=True, help='empresa de origen: solo se mueve lo que esté en ella')
    p.add_argument('--apply', action='store_true')
    a = p.parse_args(argv)
    clave = a.password or os.environ.get('ODOO_PASSWORD') or getpass.getpass('Contraseña: ')
    base = a.url.rstrip('/')
    uid = xmlrpc.client.ServerProxy(base + '/xmlrpc/2/common').authenticate(a.db, a.user, clave, {})
    if not uid:
        sys.exit('Usuario o contraseña incorrectos.')
    m = xmlrpc.client.ServerProxy(base + '/xmlrpc/2/object')

    def call(model, meth, *args, **kw):
        return m.execute_kw(a.db, uid, clave, model, meth, list(args), kw)

    empresas = call('res.company', 'search_read', [], fields=['name'])
    destino = [e for e in empresas if e['name'] == a.empresa]
    if not destino:
        sys.exit('No existe la empresa "%s". Disponibles: %s' % (
            a.empresa, ', '.join(e['name'] for e in empresas)))
    destino = destino[0]['id']
    origen = [e for e in empresas if e['name'] == a.desde]
    if not origen:
        sys.exit('No existe la empresa de origen "%s".' % a.desde)
    origen = origen[0]['id']
    if origen == destino:
        sys.exit('El origen y el destino son la misma empresa.')
    ctx = {'allowed_company_ids': [e['id'] for e in empresas], 'active_test': False}

    print('Destino: %s (id %s). Modo: %s' % (a.empresa, destino, 'APLICAR' if a.apply else 'SIMULACIÓN'))
    for modelo, extra in MODELOS:
        ids = call(modelo, 'search', [('company_id', '=', origen)] + extra, context=ctx)
        print('  %-22s en %s: %d' % (modelo, a.desde, len(ids)))
        if a.apply and ids:
            for i in range(0, len(ids), 200):
                call(modelo, 'write', ids[i:i + 200], {'company_id': destino}, context=ctx)
            print('  %-22s movidos' % '')
    if not a.apply:
        print('\nNada se modificó. Repita con --apply para aplicar.')


if __name__ == '__main__':
    main()
