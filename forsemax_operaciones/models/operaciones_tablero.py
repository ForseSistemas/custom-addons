# -*- coding: utf-8 -*-
from odoo import api, fields, models

GRUPOS_ALERTAS = (
    'forsemax_operaciones.group_operaciones_asistente,'
    'forsemax_operaciones.group_operaciones_medico,'
    'forsemax_operaciones.group_operaciones_talento_humano'
)


class OperacionesTablero(models.Model):
    """Tablero de inicio: un único registro cuyos contadores se calculan al abrirlo.

    Cada contador abre el listado correspondiente ya filtrado.
    """
    _name = 'operaciones.tablero'
    _description = 'Tablero de Operaciones'

    name = fields.Char(default='Tablero de Operaciones', readonly=True)
    fecha_hoy = fields.Date(compute='_compute_contadores')
    currency_id = fields.Many2one('res.currency', compute='_compute_contadores')
    novedades_hoy = fields.Integer(compute='_compute_contadores')
    faltos_hoy = fields.Integer(compute='_compute_contadores')
    sin_cobertura = fields.Integer(compute='_compute_contadores')
    pagos_pendientes = fields.Integer(compute='_compute_contadores')
    monto_pendiente = fields.Monetary(compute='_compute_contadores', currency_field='currency_id')
    personal_activo = fields.Integer(compute='_compute_contadores')
    # Solo lo ven quienes pueden atender alertas
    alertas_activas = fields.Integer(compute='_compute_contadores', groups=GRUPOS_ALERTAS)

    def _compute_contadores(self):
        Novedad = self.env['operaciones.novedad']
        hoy = fields.Date.context_today(self)
        pendientes = Novedad.search([('estado_pago', '=', 'pendiente')])
        datos = {
            'fecha_hoy': hoy,
            'currency_id': self.env.company.currency_id.id,
            'novedades_hoy': Novedad.search_count([('fecha', '=', hoy)]),
            'faltos_hoy': Novedad.search_count([('fecha', '=', hoy), ('tipo', '=', 'falto')]),
            'sin_cobertura': Novedad.search_count([('pendiente_cobertura', '=', True)]),
            'pagos_pendientes': len(pendientes),
            'monto_pendiente': sum(pendientes.mapped('monto')),
            'personal_activo': self.env['hr.employee'].sudo().search_count([]),
        }
        # Se cuenta con sudo, pero el campo solo se lee con los grupos de GRUPOS_ALERTAS
        datos['alertas_activas'] = self.env['operaciones.alerta'].sudo().search_count(
            [('state', '=', 'activa')])
        for rec in self:
            rec.update(datos)

    # ---------- Acciones: abren el listado ya filtrado ----------

    @api.model
    def _abrir_novedades(self, contexto, nombre):
        accion = self.env['ir.actions.act_window']._for_xml_id(
            'forsemax_operaciones.action_operaciones_novedad')
        accion.update({'context': contexto, 'name': nombre})
        return accion

    def action_ver_novedades_hoy(self):
        return self._abrir_novedades({'search_default_hoy': 1}, 'Novedades de hoy')

    def action_ver_faltos_hoy(self):
        return self._abrir_novedades(
            {'search_default_hoy': 1, 'search_default_faltos': 1}, 'Faltos de hoy')

    def action_ver_sin_cobertura(self):
        return self._abrir_novedades({'search_default_sin_cobertura': 1}, 'Sin cobertura')

    def action_ver_pagos_pendientes(self):
        return self._abrir_novedades(
            {'search_default_pago_pendiente': 1}, 'Pagos pendientes')

    def action_ver_alertas(self):
        return self.env['ir.actions.act_window']._for_xml_id(
            'forsemax_operaciones.action_operaciones_alerta')
