# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

TURNOS = [
    ('diurno', 'Diurno'),
    ('nocturno', 'Nocturno'),
    ('administrativo', 'Administrativo'),
]

TIPOS_NOVEDAD = [
    ('falto', 'Falto'),
    ('adelanto_guardia', 'Adelanto de guardia'),
    ('apoyo', 'Apoyo'),
    ('cambio', 'Cambio'),
    ('custodia', 'Custodia'),
    ('descanso_medico', 'Descanso médico'),
    ('fluvial', 'Fluvial'),
    ('hueca', 'Hueca'),
    ('incremento', 'Incremento'),
    ('asistencia_medica', 'Asistencia médica'),
    ('patrulla_reaccion', 'Patrulla de reacción'),
    ('permiso_paternidad', 'Permiso paternidad'),
    ('renuncia', 'Renuncia'),
    ('cita_medica', 'Cita médica'),
    ('calamidad_domestica', 'Calamidad doméstica'),
]

# Tipos que necesitan a alguien que cubra el turno
TIPOS_COBERTURA = (
    'falto', 'cambio', 'descanso_medico', 'asistencia_medica',
    'permiso_paternidad', 'hueca', 'adelanto_guardia',
)
# Tipos que generan un pago al agente que cubre
TIPOS_PAGO = (
    'falto', 'cambio', 'asistencia_medica', 'permiso_paternidad', 'hueca',
    'apoyo', 'custodia', 'fluvial', 'incremento', 'patrulla_reaccion',
    'adelanto_guardia',
)
# Tipos que justifican la ausencia
TIPOS_JUSTIFICADOS = (
    'descanso_medico', 'asistencia_medica', 'calamidad_domestica', 'cita_medica',
)
# Color de la tarjeta/calendario según el tipo (índices de color de Odoo)
COLOR_POR_TIPO = {
    'falto': 1,                # rojo
    'renuncia': 9,             # fucsia
    'adelanto_guardia': 3,     # amarillo
    'cambio': 3,
    'hueca': 3,
    'descanso_medico': 10,     # verde
    'asistencia_medica': 10,
    'cita_medica': 10,
    'calamidad_domestica': 10,
    'permiso_paternidad': 4,   # celeste
}
COLOR_OTROS = 7                # azul medio: apoyo, custodia, fluvial, incremento, patrulla
# Origen de las novedades que pasan por las reglas de registro manual
ORIGENES_MANUALES = ('central', 'talento_humano')
# Origenes cuyo justificado absorbe el FALTO previo (incluye el certificado médico)
ORIGENES_ABSORBEN = ORIGENES_MANUALES + ('medico_auto',)


class OperacionesNovedad(models.Model):
    _name = 'operaciones.novedad'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Novedad de Turno'
    _order = 'fecha desc, id desc'

    name = fields.Char(compute='_compute_name', store=True)

    # ---------- Turno y agente ----------
    fecha = fields.Date(
        required=True, index=True, default=fields.Date.context_today, tracking=True,
    )
    turno = fields.Selection(TURNOS, required=True, default='diurno', tracking=True)
    centralista_id = fields.Many2one(
        'res.users', string='Registrado por', default=lambda self: self.env.user,
    )
    cedula_buscar = fields.Char(
        string='Buscar por cédula',
        help='Escriba la cédula del agente para completar sus datos.',
    )
    employee_id = fields.Many2one(
        'hr.employee', string='Agente', required=True, index=True, tracking=True,
    )
    cedula = fields.Char(related='employee_id.identification_id', store=True, string='Cédula')
    puesto_agente_id = fields.Many2one(
        'operaciones.puesto', related='employee_id.puesto_id', store=True,
        string='Puesto Asignado',
    )
    puesto_id = fields.Many2one(
        'operaciones.puesto', string='Puesto de la Novedad',
        compute='_compute_puesto', store=True, readonly=False, precompute=True,
    )

    # ---------- Novedad ----------
    tipo = fields.Selection(TIPOS_NOVEDAD, required=True, index=True, tracking=True)
    motivo = fields.Char()
    observaciones = fields.Text()
    origen = fields.Selection(
        [
            ('central', 'Central operativa'),
            ('talento_humano', 'Talento humano'),
            ('medico_auto', 'Certificado médico'),
            ('adelanto_auto', 'Adelanto automático'),
        ],
        default='central', required=True,
    )
    justificado = fields.Boolean(
        compute='_compute_justificado', store=True, readonly=False,
    )
    no_es_falta = fields.Boolean(
        help='Exención automática: el turno no cuenta como falta.',
    )
    adelanto_origen_id = fields.Many2one('operaciones.novedad', string='Adelanto de origen')

    color = fields.Integer(compute='_compute_color', store=True)

    requiere_cobertura = fields.Boolean(compute='_compute_requiere')
    requiere_pago = fields.Boolean(compute='_compute_requiere')

    # ---------- Cobertura y pago ----------
    cubre_cedula_buscar = fields.Char(string='Buscar cédula de quien cubre')
    cubre_id = fields.Many2one('hr.employee', string='Agente que Cubre', index=True)
    pendiente_cobertura = fields.Boolean(
        compute='_compute_pendiente_cobertura', store=True,
    )
    tipo_pago = fields.Selection(
        [('guardia_pagada', 'Guardia pagada'), ('adelanto_guardia', 'Adelanto de guardia')],
    )
    currency_id = fields.Many2one(
        'res.currency', default=lambda self: self.env.company.currency_id,
    )
    monto = fields.Monetary(currency_field='currency_id')
    estado_pago = fields.Selection(
        [('no_aplica', 'No aplica'), ('pendiente', 'Pendiente'), ('pagado', 'Pagado')],
        default='no_aplica', required=True, tracking=True,
    )

    pago_ids = fields.One2many('operaciones.pago', 'novedad_id', string='Pagos')

    company_id = fields.Many2one(
        'res.company', default=lambda self: self.env.company,
    )

    # ==========================================
    # CAMPOS CALCULADOS
    # ==========================================

    @api.depends('tipo', 'employee_id', 'fecha')
    def _compute_name(self):
        etiquetas = dict(self._fields['tipo'].selection)
        for rec in self:
            rec.name = '%s - %s' % (etiquetas.get(rec.tipo, ''), rec.employee_id.name or '')

    @api.depends('employee_id')
    def _compute_puesto(self):
        for rec in self:
            rec.puesto_id = rec.employee_id.puesto_id

    @api.depends('tipo')
    def _compute_justificado(self):
        for rec in self:
            rec.justificado = rec.tipo in TIPOS_JUSTIFICADOS

    @api.depends('tipo')
    def _compute_color(self):
        for rec in self:
            rec.color = COLOR_POR_TIPO.get(rec.tipo, COLOR_OTROS)

    @api.depends('tipo')
    def _compute_requiere(self):
        for rec in self:
            rec.requiere_cobertura = rec.tipo in TIPOS_COBERTURA
            rec.requiere_pago = rec.tipo in TIPOS_PAGO

    @api.depends('tipo', 'cubre_id')
    def _compute_pendiente_cobertura(self):
        for rec in self:
            rec.pendiente_cobertura = rec.tipo in TIPOS_COBERTURA and not rec.cubre_id

    # ==========================================
    # BÚSQUEDA POR CÉDULA (como en el sistema anterior)
    # ==========================================

    def _empleado_por_cedula(self, cedula):
        cedula = (cedula or '').strip()
        if len(cedula) < 10:
            return None, None
        empleado = self.env['hr.employee'].sudo().search(
            [('identification_id', '=', cedula)], limit=1,
        )
        if empleado:
            return empleado, None
        return None, {'warning': {
            'title': _('Cédula no encontrada'),
            'message': _('No hay un empleado activo con la cédula %s.', cedula),
        }}

    @api.onchange('cedula_buscar')
    def _onchange_cedula_buscar(self):
        empleado, aviso = self._empleado_por_cedula(self.cedula_buscar)
        if empleado:
            self.employee_id = empleado
        return aviso

    @api.onchange('cubre_cedula_buscar')
    def _onchange_cubre_cedula_buscar(self):
        empleado, aviso = self._empleado_por_cedula(self.cubre_cedula_buscar)
        if empleado:
            self.cubre_id = empleado
        return aviso

    # ==========================================
    # REGLAS DE NEGOCIO
    # ==========================================

    @api.constrains('employee_id', 'fecha', 'turno', 'tipo')
    def _check_duplicado(self):
        for rec in self:
            duplicado = self.search_count([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('fecha', '=', rec.fecha),
                ('turno', '=', rec.turno),
                ('tipo', '=', rec.tipo),
            ])
            if duplicado:
                raise ValidationError(_(
                    'Ya existe "%(tipo)s" para %(agente)s en el turno %(turno)s del %(fecha)s.',
                    tipo=dict(self._fields['tipo'].selection)[rec.tipo],
                    agente=rec.employee_id.name,
                    turno=dict(self._fields['turno'].selection)[rec.turno],
                    fecha=rec.fecha,
                ))

    @api.constrains('employee_id', 'cubre_id')
    def _check_cubre_distinto(self):
        for rec in self:
            if rec.cubre_id and rec.cubre_id == rec.employee_id:
                raise ValidationError(_('Un agente no puede cubrirse a sí mismo.'))

    @api.constrains('cubre_id', 'fecha', 'turno')
    def _check_cobertura_unica(self):
        """Un agente no puede cubrir a dos personas en el mismo turno y fecha."""
        for rec in self.filtered('cubre_id'):
            otra = self.search([
                ('id', '!=', rec.id),
                ('cubre_id', '=', rec.cubre_id.id),
                ('fecha', '=', rec.fecha),
                ('turno', '=', rec.turno),
            ], limit=1)
            if otra:
                raise ValidationError(_(
                    '%(cubre)s ya está cubriendo a %(otro)s en el turno %(turno)s del %(fecha)s.',
                    cubre=rec.cubre_id.name,
                    otro=otra.employee_id.name,
                    turno=dict(self._fields['turno'].selection)[rec.turno],
                    fecha=rec.fecha,
                ))

    @api.constrains('employee_id', 'fecha', 'turno', 'tipo', 'origen')
    def _check_reglas_de_registro(self):
        """Reglas del registro manual: justificaciones y exenciones por adelanto."""
        etiquetas = dict(self._fields['tipo'].selection)
        for rec in self.filtered(lambda r: r.origen in ORIGENES_MANUALES):
            otras = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('fecha', '=', rec.fecha),
            ])
            if rec.tipo not in TIPOS_JUSTIFICADOS:
                justificada = otras.filtered(
                    lambda o: o.justificado or o.tipo in TIPOS_JUSTIFICADOS
                )[:1]
                if justificada:
                    raise ValidationError(_(
                        'No se puede registrar %(tipo)s: el agente ya tiene %(existente)s '
                        'justificado para esta fecha.',
                        tipo=etiquetas[rec.tipo], existente=etiquetas[justificada.tipo],
                    ))
            if rec.tipo == 'falto':
                exenta = otras.filtered(
                    lambda o: o.origen == 'adelanto_auto' and o.turno == rec.turno
                )[:1]
                if exenta:
                    raise ValidationError(_(
                        'Este agente tiene un adelanto de guardia que lo exime de FALTO '
                        'en el turno %(turno)s del %(fecha)s. No corresponde registrar FALTO.',
                        turno=dict(self._fields['turno'].selection)[rec.turno],
                        fecha=rec.fecha,
                    ))

    @api.model
    def _absorber_faltos(self, vals):
        """Un justificado (por ejemplo un certificado) absorbe el FALTO previo del
        mismo día: se traspasa la cobertura y se elimina el FALTO."""
        empleado = vals.get('employee_id')
        if not empleado:
            return 0, []
        fecha = fields.Date.to_date(vals.get('fecha')) or fields.Date.context_today(self)
        faltos = self.sudo().search([
            ('employee_id', '=', empleado),
            ('fecha', '=', fecha),
            ('tipo', '=', 'falto'),
        ])
        for falto in faltos:
            if falto.cubre_id:
                vals.update({
                    'cubre_id': falto.cubre_id.id,
                    'monto': falto.monto,
                    'tipo_pago': falto.tipo_pago,
                    'estado_pago': falto.estado_pago,
                })
        cantidad = len(faltos)
        # Un falto ya pagado conserva su pago: se elimina después de mover el pago
        # a la novedad nueva (ver create).
        con_pago = faltos.filtered('pago_ids')
        # Se libera la cobertura para que no choque con la regla de unicidad.
        con_pago.with_context(mover_pago=True).write({'cubre_id': False})
        (faltos - con_pago).unlink()
        return cantidad, con_pago.ids

    @api.model_create_multi
    def create(self, vals_list):
        absorbidos = []
        faltos_con_pago = []
        for vals in vals_list:
            cantidad = 0
            if (
                vals.get('origen', 'central') in ORIGENES_ABSORBEN
                and vals.get('tipo') in TIPOS_JUSTIFICADOS
            ):
                cantidad, con_pago = self._absorber_faltos(vals)
                faltos_con_pago.extend(con_pago)
            absorbidos.append(cantidad)
            # El formulario web envía estado_pago='no_aplica' por defecto: también se corrige.
            if (
                vals.get('tipo') in TIPOS_PAGO and (vals.get('monto') or 0) > 0
                and vals.get('estado_pago', 'no_aplica') == 'no_aplica'
            ):
                vals['estado_pago'] = 'pendiente'
        records = super().create(vals_list)
        if faltos_con_pago:
            self._mover_pagos_de_faltos(records, faltos_con_pago)
        for rec, cantidad in zip(records, absorbidos):
            if cantidad:
                rec.message_post(body=_(
                    'Se absorbió un FALTO previo: su cobertura se transfirió a esta novedad.'
                ))
            if rec.origen in ORIGENES_MANUALES:
                rec._disparar_reglas()
        return records

    @api.model
    def _mover_pagos_de_faltos(self, nuevas, faltos_ids):
        faltos = self.sudo().browse(faltos_ids)
        for falto in faltos:
            destino = nuevas.filtered(
                lambda n: n.employee_id == falto.employee_id and n.fecha == falto.fecha
            )[:1]
            if destino:
                falto.pago_ids.sudo().with_context(mover_pago=True).write(
                    {'novedad_id': destino.id})
                destino.sudo().estado_pago = 'pagado'
        faltos.unlink()

    def action_registrar_pago(self):
        self.ensure_one()
        if self.estado_pago != 'pendiente':
            raise UserError(_('Esta novedad no tiene un pago pendiente.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Registrar pago'),
            'res_model': 'operaciones.pago',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_novedad_id': self.id, 'default_monto_base': self.monto,
                        'default_beneficiario': self.cubre_id.sudo().name,
                        'default_cedula_beneficiario': self.cubre_id.sudo().identification_id},
        }

    def write(self, vals):
        if {'monto', 'cubre_id'} & set(vals):
            pagadas = self.filtered(lambda n: n.estado_pago == 'pagado' and n.pago_ids)
            if pagadas and not self.env.context.get('mover_pago'):
                raise UserError(_(
                    'No se puede cambiar el monto ni quien cubre en una novedad ya pagada. '
                    'Elimine primero el pago (solo el director puede hacerlo).'))
        res = super().write(vals)
        if 'estado_pago' not in vals and ({'tipo', 'monto'} & set(vals)):
            self.filtered(
                lambda n: n.estado_pago == 'no_aplica' and n.tipo in TIPOS_PAGO
                and (n.monto or 0) > 0
            ).write({'estado_pago': 'pendiente'})
        return res

    def _disparar_reglas(self):
        self.ensure_one()
        if self.tipo == 'falto':
            self._verificar_ausencias_consecutivas()
        elif self.tipo == 'renuncia':
            self._crear_alerta_renuncia()
        elif self.tipo == 'adelanto_guardia' and self.cubre_id:
            self._generar_adelanto_siguiente_turno()

    # ---------- Adelanto de guardia ----------

    def _generar_adelanto_siguiente_turno(self):
        """El agente que cubrió dobló turno: en su siguiente turno no trabaja, pero no
        debe registrarse como FALTO. Se genera una novedad automática que lo exime."""
        self.ensure_one()
        if self.turno == 'diurno':
            turno, fecha = 'nocturno', self.fecha
        elif self.turno == 'nocturno':
            turno, fecha = 'diurno', self.fecha + timedelta(days=1)
        else:
            return
        existente = self.sudo().search_count([
            ('employee_id', '=', self.cubre_id.id),
            ('fecha', '=', fecha),
            ('turno', '=', turno),
            ('tipo', '=', 'adelanto_guardia'),
        ])
        if existente:
            return
        etiquetas = dict(self._fields['turno'].selection)
        self.sudo().create({
            'origen': 'adelanto_auto',
            'tipo': 'adelanto_guardia',
            'employee_id': self.cubre_id.id,
            'fecha': fecha,
            'turno': turno,
            'puesto_id': self.puesto_id.id,
            'centralista_id': self.centralista_id.id,
            'no_es_falta': True,
            'adelanto_origen_id': self.id,
            'motivo': _(
                'Adelantó guardia cubriendo a %(nombre)s en el turno %(turno)s del %(fecha)s',
                nombre=self.employee_id.name, turno=etiquetas[self.turno], fecha=self.fecha,
            ),
            'observaciones': _(
                'Generado automáticamente. No registrar FALTO. '
                'Requiere cobertura con GUARDIA PAGADA.'
            ),
        })

    # ---------- Alertas ----------

    def _verificar_ausencias_consecutivas(self):
        """3 o más faltas injustificadas en días seguidos, hasta la más reciente."""
        self.ensure_one()
        faltos = self.sudo().search([
            ('employee_id', '=', self.employee_id.id),
            ('tipo', '=', 'falto'),
            ('justificado', '=', False),
            ('no_es_falta', '=', False),
            ('origen', 'in', list(ORIGENES_MANUALES)),
        ])
        fechas = sorted(set(faltos.mapped('fecha')))
        if self.fecha not in fechas:
            return
        # Racha de días seguidos que incluye la fecha de este registro (aunque se
        # registre tarde, por detrás de un falto más reciente).
        pos = fechas.index(self.fecha)
        ini = fin = pos
        while ini > 0 and (fechas[ini] - fechas[ini - 1]).days == 1:
            ini -= 1
        while fin < len(fechas) - 1 and (fechas[fin + 1] - fechas[fin]).days == 1:
            fin += 1
        consecutivas = fin - ini + 1
        if consecutivas < 3:
            return
        inicio, fin_fecha = fechas[ini], fechas[fin]
        Alerta = self.env['operaciones.alerta'].sudo()
        activa = Alerta.search([
            ('employee_id', '=', self.employee_id.id),
            ('tipo', '=', 'consecutivas'),
            ('state', '=', 'activa'),
            ('fecha_inicio', '<=', fin_fecha),
            ('fecha_fin', '>=', inicio),
        ], limit=1)
        if activa:
            # La racha sigue o se completó por atrás: se actualiza en vez de duplicar.
            if (activa.fecha_inicio, activa.fecha_fin) != (inicio, fin_fecha):
                activa.write({
                    'dias_consecutivos': consecutivas,
                    'fecha_inicio': inicio,
                    'fecha_fin': fin_fecha,
                })
            return
        Alerta.create({
            'tipo': 'consecutivas',
            'employee_id': self.employee_id.id,
            'dias_consecutivos': consecutivas,
            'fecha_inicio': inicio,
            'fecha_fin': fin_fecha,
        })

    def _crear_alerta_renuncia(self):
        self.ensure_one()
        Alerta = self.env['operaciones.alerta'].sudo()
        if Alerta.search_count([
            ('employee_id', '=', self.employee_id.id),
            ('tipo', '=', 'renuncia'),
            ('state', '=', 'activa'),
        ]):
            return
        Alerta.create({
            'tipo': 'renuncia',
            'employee_id': self.employee_id.id,
            'fecha_inicio': self.fecha,
            'fecha_fin': self.fecha,
            'observaciones': _('Agente marcado como RENUNCIA: requiere gestión inmediata.'),
        })
