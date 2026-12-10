# -*- coding: utf-8 -*-
{
    'name': 'Operaciones FORSEMAX',
    'version': '17.0.1.2.0',
    'summary': 'Novedades de turno, coberturas y alertas de ausentismo del personal operativo',
    'description': """
Operaciones FORSEMAX
====================

Pasa a Odoo el sistema de gestión operativa del personal de seguridad.

Fase 1:

* Puestos de servicio (centros de costo) y su personal.
* Novedades de turno (faltos, cambios, coberturas, descansos médicos, etc.)
  con las reglas del sistema anterior: sin duplicados, un certificado absorbe
  el falto previo, el adelanto de guardia exime el turno siguiente y un agente
  no cubre dos veces en el mismo turno.
* Alertas de ausentismo: 3 o más faltas consecutivas y renuncias.
* Perfiles: centralista, asistente, contabilidad, médico, talento humano y
  director/gerencia, con permisos aplicados en el servidor.

Siguientes fases: pagos de coberturas, certificados médicos y formulario
público, dashboard, informes PDF y nómina.
    """,
    'author': 'Forsemax',
    'category': 'Human Resources',
    'license': 'LGPL-3',
    'depends': ['base', 'mail', 'hr', 'hr_contract'],
    'data': [
        'security/operaciones_groups.xml',
        'security/ir.model.access.csv',
        'security/operaciones_rules.xml',
        'data/operaciones_data.xml',
        'views/operaciones_puesto_views.xml',
        'views/hr_employee_views.xml',
        'views/operaciones_novedad_views.xml',
        'views/operaciones_alerta_views.xml',
        'views/operaciones_pago_views.xml',
        'views/operaciones_tablero_views.xml',
        'views/operaciones_menus.xml',
    ],
    'assets': {
        'web.assets_backend': ['forsemax_operaciones/static/src/scss/operaciones.scss'],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
}
