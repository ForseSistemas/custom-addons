# -*- coding: utf-8 -*-
from odoo import fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    puesto_id = fields.Many2one(
        'operaciones.puesto',
        string='Puesto Asignado',
        tracking=True,
        index=True,
    )
    subarea = fields.Char(string='Subárea / Zona')
