# -*- coding: utf-8 -*-
from datetime import date, timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

METODOS_PAGO = [
    ('transferencia', 'Transferencia bancaria'),
    ('banco_barrio', 'Banco del Barrio'),
    ('cajero', 'Cajero automático'),
]
# Recargo fijo (USD) que cobra cada método; la transferencia no tiene costo.
RECARGO_POR_METODO = {'transferencia': 0.0, 'banco_barrio': 0.50, 'cajero': 0.45}

BANCOS = [
    ('pichincha', 'Banco Pichincha'), ('guayaquil', 'Banco de Guayaquil'),
    ('pacifico', 'Banco del Pacífico'), ('produbanco', 'Produbanco'),
    ('bolivariano', 'Banco Bolivariano'), ('internacional', 'Banco Internacional'),
    ('austro', 'Banco del Austro'), ('loja', 'Banco de Loja'),
    ('machala', 'Banco de Machala'), ('solidario', 'Banco Solidario'),
    ('procredit', 'Banco ProCredit'), ('banecuador', 'BanEcuador'),
    ('jep', 'Cooperativa JEP'), ('otra_cooperativa', 'Otra cooperativa'),
    ('otro', 'Otro'),
]


def periodo_nomina(fecha):
    """Periodo de nómina (del 21 al 20) al que pertenece una fecha."""
    if fecha.day >= 21:
        inicio = date(fecha.year, fecha.month, 21)
        mes_fin = date(fecha.year, fecha.month, 1) + timedelta(days=32)
        fin = date(mes_fin.year, mes_fin.month, 20)
    else:
        fin = date(fecha.year, fecha.month, 20)
        mes_ini = date(fecha.year, fecha.month, 1) - timedelta(days=1)
        inicio = date(mes_ini.year, mes_ini.month, 21)
    return inicio, fin


class OperacionesPago(models.Model):
    _name = 'operaciones.pago'
    _inherit = ['mail.thread']
    _description = 'Pago de cobertura'
    _order = 'fecha_pago desc, id desc'

    novedad_id = fields.Many2one(
        'operaciones.novedad', string='Novedad', required=True, index=True,
        ondelete='restrict', domain="[('estado_pago', '=', 'pendiente')]",
    )
    name = fields.Char(compute='_compute_name', store=True)
    fecha_novedad = fields.Date(related='novedad_id.fecha', store=True, string='Fecha del turno')
    puesto_id = fields.Many2one(related='novedad_id.puesto_id', store=True, string='Puesto')
    tipo_novedad = fields.Selection(related='novedad_id.tipo', store=True, string='Tipo')
    cubre_id = fields.Many2one(related='novedad_id.cubre_id', store=True, string='Agente que cubre')
    periodo_inicio = fields.Date(compute='_compute_periodo', store=True)
    periodo_fin = fields.Date(compute='_compute_periodo', store=True)
    periodo = fields.Char(
        compute='_compute_periodo', store=True, string='Periodo de nómina',
        help='Periodo del 21 al 20, identificado por el mes en que termina.',
    )

    metodo = fields.Selection(METODOS_PAGO, required=True, default='transferencia', tracking=True)
    banco = fields.Selection(BANCOS)
    tipo_cuenta = fields.Selection([('ahorros', 'Ahorros'), ('corriente', 'Corriente')])
    nro_cuenta = fields.Char(string='Número de cuenta')
    beneficiario = fields.Char(required=True, tracking=True)
    cedula_beneficiario = fields.Char(string='Cédula del beneficiario')
    comprobante = fields.Char(string='Nº de comprobante / referencia', required=True, tracking=True)
    comprobante_imagen = fields.Binary(string='Foto del comprobante', attachment=True)
    comprobante_nombre = fields.Char()

    currency_id = fields.Many2one(
        'res.currency', default=lambda self: self.env.company.currency_id,
    )
    monto_base = fields.Monetary(currency_field='currency_id', required=True, tracking=True)
    recargo = fields.Monetary(currency_field='currency_id', default=0.0, tracking=True)
    total = fields.Monetary(
        currency_field='currency_id', compute='_compute_total', store=True,
    )
    fecha_pago = fields.Datetime(required=True, default=fields.Datetime.now, tracking=True)
    pagado_por_id = fields.Many2one(
        'res.users', string='Pagado por', default=lambda self: self.env.user, readonly=True,
    )
    observaciones = fields.Text()
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company)

    _sql_constraints = [
        ('novedad_unica', 'unique(novedad_id)', 'Esta novedad ya tiene un pago registrado.'),
        ('monto_base_positivo', 'CHECK(monto_base > 0)', 'El monto base debe ser mayor que cero.'),
        ('recargo_no_negativo', 'CHECK(recargo >= 0)', 'El recargo no puede ser negativo.'),
    ]

    @api.depends('novedad_id', 'comprobante')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s · %s' % (rec.comprobante or '', rec.novedad_id.name or '')

    @api.depends('monto_base', 'recargo')
    def _compute_total(self):
        for rec in self:
            rec.total = (rec.monto_base or 0.0) + (rec.recargo or 0.0)

    @api.depends('fecha_novedad')
    def _compute_periodo(self):
        for rec in self:
            if rec.fecha_novedad:
                rec.periodo_inicio, rec.periodo_fin = periodo_nomina(rec.fecha_novedad)
                rec.periodo = rec.periodo_fin.strftime('%Y-%m')
            else:
                rec.periodo_inicio = rec.periodo_fin = rec.periodo = False

    @api.constrains('metodo', 'banco', 'tipo_cuenta', 'nro_cuenta')
    def _check_datos_bancarios(self):
        for rec in self:
            if rec.metodo == 'transferencia' and not (
                rec.banco and rec.tipo_cuenta and (rec.nro_cuenta or '').strip()
            ):
                raise ValidationError(_(
                    'La transferencia requiere banco, tipo y número de cuenta.'))

    @api.constrains('novedad_id')
    def _check_novedad_pagable(self):
        for rec in self:
            nov = rec.novedad_id
            if (nov.monto or 0) <= 0:
                raise ValidationError(_(
                    'La novedad "%s" no tiene un monto a pagar.', nov.display_name))

    # ---------- Valores por defecto ----------

    @api.onchange('metodo')
    def _onchange_metodo(self):
        self.recargo = RECARGO_POR_METODO.get(self.metodo, 0.0)

    @api.onchange('novedad_id')
    def _onchange_novedad_id(self):
        nov = self.novedad_id
        if not nov:
            return
        self.monto_base = nov.monto
        cubre = nov.cubre_id.sudo()
        self.beneficiario = cubre.name or False
        self.cedula_beneficiario = cubre.identification_id or False
        # Reutiliza los datos bancarios del último pago a la misma persona
        previo = self.search(
            [('cubre_id', '=', nov.cubre_id.id), ('metodo', '=', 'transferencia')],
            order='fecha_pago desc, id desc', limit=1,
        ) if nov.cubre_id else self.browse()
        if previo:
            self.banco = previo.banco
            self.tipo_cuenta = previo.tipo_cuenta
            self.nro_cuenta = previo.nro_cuenta

    @api.model_create_multi
    def create(self, vals_list):
        Novedad = self.env['operaciones.novedad']
        for vals in vals_list:
            nov = Novedad.browse(vals.get('novedad_id'))
            if nov and nov.estado_pago != 'pendiente':
                raise UserError(_(
                    'La novedad "%s" no tiene un pago pendiente.', nov.display_name))
            if 'recargo' not in vals:
                vals['recargo'] = RECARGO_POR_METODO.get(vals.get('metodo', 'transferencia'), 0.0)
            if nov and 'monto_base' not in vals:
                vals['monto_base'] = nov.monto
            vals['pagado_por_id'] = self.env.uid
        pagos = super().create(vals_list)
        # Contabilidad no edita novedades: el cambio de estado lo hace el sistema.
        pagos.novedad_id.sudo().write({'estado_pago': 'pagado'})
        return pagos

    def action_guardar_cerrar(self):
        return {'type': 'ir.actions.act_window_close'}

    def write(self, vals):
        if 'novedad_id' in vals and not self.env.context.get('mover_pago'):
            raise UserError(_('No se puede cambiar la novedad de un pago registrado.'))
        return super().write(vals)

    def unlink(self):
        novedades = self.novedad_id
        res = super().unlink()
        novedades.sudo().write({'estado_pago': 'pendiente'})
        return res
