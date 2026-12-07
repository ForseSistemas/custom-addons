# -*- coding: utf-8 -*-
from odoo import _, api, fields, models

# Grupos a los que se avisa según el tipo de alerta
NOTIFICAR_A = {
    'consecutivas': (
        'group_operaciones_director', 'group_operaciones_asistente', 'group_operaciones_medico',
    ),
    'renuncia': ('group_operaciones_director', 'group_operaciones_asistente'),
}


class OperacionesAlerta(models.Model):
    _name = 'operaciones.alerta'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Alerta de Ausentismo'
    _order = 'fecha_deteccion desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)
    tipo = fields.Selection(
        [('consecutivas', 'Faltas consecutivas'), ('renuncia', 'Renuncia')],
        required=True, index=True,
    )
    employee_id = fields.Many2one('hr.employee', string='Agente', required=True, index=True)
    cedula = fields.Char(related='employee_id.identification_id', store=True, string='Cédula')
    dias_consecutivos = fields.Integer(string='Días consecutivos')
    fecha_inicio = fields.Date()
    fecha_fin = fields.Date()
    fecha_deteccion = fields.Date(default=fields.Date.context_today)
    state = fields.Selection(
        [('activa', 'Activa'), ('atendida', 'Atendida')],
        default='activa', required=True, tracking=True, index=True,
    )
    observaciones = fields.Text()
    atendido_por_id = fields.Many2one('res.users', string='Atendida por', readonly=True)
    fecha_atencion = fields.Date(readonly=True)

    @api.depends('tipo', 'employee_id', 'fecha_fin')
    def _compute_name(self):
        etiquetas = dict(self._fields['tipo'].selection)
        for rec in self:
            rec.name = '%s - %s' % (etiquetas.get(rec.tipo, ''), rec.employee_id.name or '')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._notificar()
        return records

    def _notificar(self):
        """Crea una tarea para cada persona de los grupos que deben enterarse."""
        for rec in self:
            usuarios = self.env['res.users']
            for xmlid in NOTIFICAR_A.get(rec.tipo, ()):
                usuarios |= self.env.ref('forsemax_operaciones.' + xmlid).sudo().users
            for usuario in usuarios.filtered('active'):
                rec.activity_schedule(
                    'mail.mail_activity_data_todo',
                    user_id=usuario.id,
                    summary=_('Alerta de ausentismo: %s', rec.name),
                )

    def action_atender(self):
        for rec in self:
            rec.write({
                'state': 'atendida',
                'atendido_por_id': self.env.user.id,
                'fecha_atencion': fields.Date.context_today(rec),
            })
            rec.sudo().activity_unlink(['mail.mail_activity_data_todo'])
