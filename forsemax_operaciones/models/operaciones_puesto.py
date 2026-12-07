# -*- coding: utf-8 -*-
from odoo import api, fields, models


class OperacionesPuesto(models.Model):
    """Puesto de servicio: el sitio donde trabaja el personal (centro de costo)."""
    _name = 'operaciones.puesto'
    _description = 'Puesto de Servicio'
    _order = 'name'

    name = fields.Char(string='Puesto / Centro de Costo', required=True, index=True)
    active = fields.Boolean(default=True)
    partner_id = fields.Many2one('res.partner', string='Cliente')
    employee_ids = fields.One2many('hr.employee', 'puesto_id', string='Personal Asignado')
    employee_count = fields.Integer(compute='_compute_employee_count', string='Personal')

    _sql_constraints = [
        ('name_uniq', 'unique(name)', 'Ya existe un puesto con ese nombre.'),
    ]

    @api.depends('employee_ids')
    def _compute_employee_count(self):
        grupos = self.env['hr.employee'].sudo()._read_group(
            [('puesto_id', 'in', self.ids)], ['puesto_id'], ['__count']
        )
        conteo = {puesto.id: cantidad for puesto, cantidad in grupos}
        for rec in self:
            rec.employee_count = conteo.get(rec.id, 0)
